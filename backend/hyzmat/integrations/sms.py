import json
import os
import stat
from pathlib import Path
from typing import Protocol
from uuid import UUID, uuid4

from django.conf import settings

from .http_json import UpstreamError, request_json


class SmsUnavailable(Exception):
    pass


class SmsGateway(Protocol):
    def send(self, *, reference: UUID, phone: str, message: str) -> None: ...


class DevFileSmsGateway:
    """A private local mailbox for development and tests."""

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)

    def send(self, *, reference: UUID, phone: str, message: str) -> None:
        try:
            self.directory.mkdir(mode=0o700, exist_ok=True)
            directory_fd = os.open(self.directory, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                info = os.fstat(directory_fd)
                if info.st_uid != os.getuid() or info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
                    raise SmsUnavailable("Development SMS directory is not private.")
                temporary_name = f".pending-{uuid4()}"
                message_fd = os.open(
                    temporary_name,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    mode=0o600,
                    dir_fd=directory_fd,
                )
                try:
                    with os.fdopen(message_fd, "w", encoding="utf-8") as output:
                        json.dump({"phone": phone, "message": message}, output, ensure_ascii=False)
                    try:
                        os.link(
                            temporary_name,
                            f"{reference}.json",
                            src_dir_fd=directory_fd,
                            dst_dir_fd=directory_fd,
                            follow_symlinks=False,
                        )
                    except FileExistsError:
                        pass
                finally:
                    os.unlink(temporary_name, dir_fd=directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            raise SmsUnavailable("SMS delivery is unavailable.") from None


class HttpSmsGateway:
    """Gateway contract; the operator must connect it to an actual licensed SMS provider."""

    def send(self, *, reference: UUID, phone: str, message: str) -> None:
        try:
            result = request_json(
                settings.HYZMAT_SMS_HTTP_URL, timeout=5, max_bytes=16_384,
                body={"reference": str(reference), "to": phone, "text": message},
                headers={"Authorization": f"Bearer {settings.HYZMAT_SMS_HTTP_TOKEN}",
                         "Idempotency-Key": str(reference)},
            )
            if not isinstance(result, dict) or result.get("accepted") is not True or result.get("reference") != str(reference):
                raise SmsUnavailable("SMS gateway did not acknowledge the reference.")
        except UpstreamError:
            raise SmsUnavailable("SMS gateway is unavailable.") from None


def sms_gateway() -> SmsGateway:
    if settings.HYZMAT_SMS_BACKEND == "http":
        return HttpSmsGateway()
    if (
        settings.ENVIRONMENT in {"development", "test"}
        and settings.HYZMAT_SMS_BACKEND == "file"
        and settings.HYZMAT_SMS_DIRECTORY
    ):
        return DevFileSmsGateway(settings.HYZMAT_SMS_DIRECTORY)
    raise SmsUnavailable("SMS provider is unavailable.")
