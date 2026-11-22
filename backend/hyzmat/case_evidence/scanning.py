import struct
from hashlib import sha256
from io import BytesIO

from django.conf import settings
from PIL import Image

from hyzmat.core.errors import DomainError
from hyzmat.integrations.private_files import scan_if_configured

from .models import MAX_EVIDENCE_BYTES, MAX_EVIDENCE_PIXELS, EvidenceMediaType, EvidenceScan

MIME_BY_FORMAT = {"JPEG": EvidenceMediaType.JPEG, "PNG": EvidenceMediaType.PNG}


def unavailable():
    return DomainError(
        "PROVIDER_UNAVAILABLE",
        "Защищённая загрузка доказательств недоступна.",
        status_code=503,
        retryable=True,
    )


def image_storage_available():
    from hyzmat.integrations.private_files import private_images_enabled

    if private_images_enabled():
        return True
    return settings.ENVIRONMENT in {"development", "test"} and getattr(
        settings, "HYZMAT_CASE_EVIDENCE_LOCAL_STORAGE", False
    )


def require_image_storage():
    if not image_storage_available():
        raise unavailable()


def payload_too_large():
    return DomainError("PAYLOAD_TOO_LARGE", "Размер файла превышает 5 МиБ.", status_code=413)


def _png_has_no_trailer(data):
    cursor = 8
    while cursor + 12 <= len(data):
        length, kind = struct.unpack_from("!I4s", data, cursor)
        cursor += 12 + length
        if kind == b"IEND":
            return length == 0 and cursor == len(data)
    return False


def validated_image(evidence, upload):
    if upload.size > MAX_EVIDENCE_BYTES:
        raise payload_too_large()
    if upload.content_type != evidence.content_type:
        raise DomainError("UNSUPPORTED_MEDIA_TYPE", "Укажите тип JPEG или PNG.", status_code=415)
    data = upload.read(MAX_EVIDENCE_BYTES + 1)
    if len(data) > MAX_EVIDENCE_BYTES:
        raise payload_too_large()
    if len(data) != evidence.size_bytes:
        raise DomainError("BAD_REQUEST", "Размер файла отличается от заявленного.")

    try:
        with Image.open(BytesIO(data), formats=tuple(MIME_BY_FORMAT)) as image:
            if (
                MIME_BY_FORMAT[image.format] != evidence.content_type
                or image.width * image.height > MAX_EVIDENCE_PIXELS
                or getattr(image, "is_animated", False)
                or (image.format == "PNG" and not _png_has_no_trailer(data))
                or (image.format == "JPEG" and not data.endswith(b"\xff\xd9"))
            ):
                raise ValueError("Unsupported image")
            image.verify()
        with Image.open(BytesIO(data), formats=tuple(MIME_BY_FORMAT)) as image:
            image.load()
    except (Image.DecompressionBombError, OSError, SyntaxError, ValueError) as exc:
        raise DomainError("BAD_REQUEST", "Требуется корректное изображение JPEG или PNG.") from exc

    scan = EvidenceScan.CLEAN if scan_if_configured(data, evidence=True) else EvidenceScan.SYNTHETIC
    return data, sha256(data).hexdigest(), scan
