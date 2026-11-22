import logging
import os
import socket
import stat
import struct
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
from time import monotonic
from uuid import UUID

from django.conf import settings

from hyzmat.core.errors import DomainError

logger = logging.getLogger(__name__)
SCAN_TIMEOUT = 5
SCAN_FRAME_BYTES = 64 * 1024
MAX_SCAN_RESPONSE_BYTES = 1024


def scan_unavailable():
    return DomainError(
        "PROVIDER_UNAVAILABLE",
        "Проверка безопасности файлов временно недоступна.",
        status_code=503,
        retryable=True,
    )


def _exchange(family, target, data):
    deadline = monotonic() + SCAN_TIMEOUT
    with socket.socket(family, socket.SOCK_STREAM) as stream:

        def set_timeout():
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError
            stream.settimeout(remaining)

        set_timeout()
        stream.connect(target)
        set_timeout()
        stream.sendall(b"zINSTREAM\0")
        for start in range(0, len(data), SCAN_FRAME_BYTES):
            chunk = data[start : start + SCAN_FRAME_BYTES]
            set_timeout()
            stream.sendall(struct.pack("!I", len(chunk)) + chunk)
        set_timeout()
        stream.sendall(b"\0" * 4)

        response = bytearray()
        while len(response) < MAX_SCAN_RESPONSE_BYTES:
            set_timeout()
            chunk = stream.recv(MAX_SCAN_RESPONSE_BYTES - len(response))
            if not chunk:
                break
            response.extend(chunk)
            if b"\0" in response:
                return bytes(response)
    return b""


def _configured_scanner(*, evidence=False):
    host = getattr(settings, "HYZMAT_PRIVATE_FILES_CLAMD_HOST", "")
    if host:
        return socket.AF_INET, (host, settings.HYZMAT_PRIVATE_FILES_CLAMD_PORT)
    unix_path = settings.HYZMAT_PRIVATE_FILES_CLAMD_SOCKET
    port = settings.HYZMAT_PRIVATE_FILES_CLAMD_LOOPBACK_PORT
    if unix_path is None and port is None and evidence:
        unix_path = settings.HYZMAT_CASE_EVIDENCE_CLAMD_SOCKET
    if unix_path is not None:
        return socket.AF_UNIX, str(unix_path)
    if port is not None:
        return socket.AF_INET, ("127.0.0.1", port)
    return None


def scanner_required(*, evidence=False):
    return _configured_scanner(evidence=evidence) is not None or settings.ENVIRONMENT not in {
        "development",
        "test",
    }


def scan_if_configured(data, *, evidence=False):
    """Return True only for an explicit clean verdict (False is the dev/test bypass)."""
    target = _configured_scanner(evidence=evidence)
    if target is None:
        if settings.ENVIRONMENT in {"development", "test"}:
            return False
        raise scan_unavailable()

    try:
        result = _exchange(*target, data)
    except OSError as exc:
        logger.warning('{"event":"private_files.scan_failed","reason":"transport"}')
        raise scan_unavailable() from exc
    if result == b"stream: OK\0":
        return True
    if result.startswith(b"stream: ") and result.endswith(b" FOUND\0") and b"\0" not in result[:-1]:
        logger.warning('{"event":"private_files.scan_rejected"}')
        code = "EVIDENCE_FILE_REJECTED" if evidence else "FILE_REJECTED"
        raise DomainError(code, "Файл отклонён проверкой безопасности.")
    logger.warning('{"event":"private_files.scan_failed","reason":"invalid_response"}')
    raise scan_unavailable()


@contextmanager
def _private_directory(path):
    descriptor = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        metadata = os.fstat(descriptor)
        if metadata.st_uid != os.getuid() or metadata.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise OSError("Private file directory has unsafe permissions")
        yield descriptor
    finally:
        os.close(descriptor)


def write_private_file(path, object_id: UUID, data: bytes) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    filename = str(object_id)
    with _private_directory(path) as directory:
        descriptor = os.open(
            filename,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory,
        )
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.fsync(directory)
        except OSError:
            os.unlink(filename, dir_fd=directory)
            raise


def remove_private_file(path, object_id: UUID) -> None:
    with _private_directory(path) as directory:
        os.unlink(str(object_id), dir_fd=directory)


def open_private_file(path, object_id: UUID, *, expected_size, expected_digest, maximum):
    if not 1 <= expected_size <= maximum:
        raise OSError("Invalid private file size")
    with _private_directory(path) as directory:
        descriptor = os.open(
            str(object_id), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
        with os.fdopen(descriptor, "rb") as stream:
            metadata = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(metadata.st_mode)
                or metadata.st_size != expected_size
                or metadata.st_uid != os.getuid()
                or metadata.st_mode & (stat.S_IRWXG | stat.S_IRWXO)
            ):
                raise OSError("Invalid private file")
            data = stream.read(maximum + 1)
    verify_private_content(data, expected_size=expected_size, expected_digest=expected_digest)
    return BytesIO(data)


def verify_private_content(data, *, expected_size, expected_digest):
    if len(data) != expected_size or sha256(data).hexdigest() != expected_digest:
        raise OSError("Private file integrity check failed")


def production_file_root(namespace):
    from .secure_volume import private_namespace

    if getattr(settings, "HYZMAT_PRIVATE_FILES_BACKEND", "disabled") != "private_volume":
        return None
    try:
        return private_namespace(settings.HYZMAT_PRIVATE_VOLUME_ROOT, namespace)
    except (OSError, ValueError, TypeError, AttributeError):
        raise DomainError("PROVIDER_UNAVAILABLE", "Защищённое хранилище недоступно.",
                          status_code=503, retryable=True) from None


def private_images_enabled():
    return getattr(settings, "HYZMAT_PRIVATE_IMAGES_BACKEND", "disabled") == "postgres"
