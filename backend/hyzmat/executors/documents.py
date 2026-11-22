import hashlib
import time
from contextlib import suppress
from io import BytesIO
from uuid import uuid4

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from PIL import Image, ImageOps
from redis.exceptions import RedisError

from hyzmat.core.errors import DomainError
from hyzmat.integrations.private_files import (
    open_private_file,
    remove_private_file,
    scan_if_configured,
    write_private_file,
)

from .models import ExecutorProfile, VerificationCase, VerificationDocument
from .services import (
    MAX_DOCUMENTS_PER_CASE,
    _check_restriction,
    _record_transition,
    check_upload,
    get_owned_case,
)

MAX_KYC_BYTES = 5 * 1024 * 1024
MAX_KYC_PIXELS = 16_000_000
CONTENT_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png"}


def throttle_upload(user):
    key = f"kyc-upload:{user.pk}:{int(time.time()) // 60}"
    try:
        count = 1 if cache.add(key, 1, timeout=120) else cache.incr(key)
    except (OSError, RedisError, ValueError) as exc:
        raise DomainError(
            "PROVIDER_UNAVAILABLE",
            "Загрузка документов временно недоступна.",
            status_code=503,
            retryable=True,
        ) from exc
    if count > 8:
        raise DomainError(
            "RATE_LIMITED", "Превышен лимит загрузок документов.", status_code=429, retryable=True
        )


def _local_root():
    from hyzmat.integrations.private_files import production_file_root

    root = production_file_root("kyc")
    if root is not None:
        return root
    if (
        settings.ENVIRONMENT not in {"development", "test"}
        or not settings.HYZMAT_KYC_LOCAL_STORAGE
        or settings.HYZMAT_KYC_ROOT is None
    ):
        raise DomainError(
            "PROVIDER_UNAVAILABLE",
            "Защищённое хранилище документов недоступно.",
            status_code=503,
            retryable=True,
        )
    return settings.HYZMAT_KYC_ROOT


def _normalize(upload):
    if upload.size > MAX_KYC_BYTES:
        raise DomainError("PAYLOAD_TOO_LARGE", "Размер файла превышает 5 МиБ.", status_code=413)

    data = upload.read(MAX_KYC_BYTES + 1)
    if len(data) > MAX_KYC_BYTES:
        raise DomainError("PAYLOAD_TOO_LARGE", "Размер файла превышает 5 МиБ.", status_code=413)
    formats = tuple(CONTENT_TYPES)
    try:
        with Image.open(BytesIO(data), formats=formats) as image:
            image_format = image.format
            content_type = CONTENT_TYPES[image_format]
            if (
                upload.content_type != content_type
                or image.width * image.height > MAX_KYC_PIXELS
                or getattr(image, "is_animated", False)
            ):
                raise ValueError("Unexpected document content")
            image.verify()

        with Image.open(BytesIO(data), formats=formats) as image:
            image = ImageOps.exif_transpose(image)
            image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
            if image_format == "JPEG":
                image = image.convert("RGB")
            # Copy pixels into a new image to drop EXIF, ICC profiles and PNG metadata.
            normalized = Image.new(image.mode, image.size)
            normalized.paste(image)
            output = BytesIO()
            normalized.save(output, format=image_format)
    except (Image.DecompressionBombError, OSError, ValueError) as exc:
        raise DomainError(
            "BAD_REQUEST", "Загрузите корректное одиночное изображение JPEG или PNG."
        ) from exc
    if output.getbuffer().nbytes > MAX_KYC_BYTES:
        raise DomainError(
            "PAYLOAD_TOO_LARGE", "Размер изображения превышает 5 МиБ.", status_code=413
        )
    scan_if_configured(data)
    return content_type, output.getvalue()


def upload_document(user, case_id, requirement_id, upload):
    case = get_owned_case(user, case_id)
    check_upload(case, requirement_id)
    _check_restriction(
        user, "executor.verify.submit", region_id=case.region_id, category_id=case.category_id
    )
    document_id = uuid4()
    root = _local_root()
    content_type, data = _normalize(upload)
    digest = hashlib.sha256(data).hexdigest()
    retained = False
    created = False
    try:
        write_private_file(root, document_id, data)
        created = True
        with transaction.atomic():
            ExecutorProfile.objects.select_for_update().get(pk=case.profile_id)
            case = VerificationCase.objects.select_for_update().get(pk=case.pk)
            check_upload(case, requirement_id)
            _check_restriction(
                user,
                "executor.verify.submit",
                region_id=case.region_id,
                category_id=case.category_id,
            )
            previous = case.documents.filter(requirement_id=requirement_id, digest=digest).first()
            if previous is not None:
                return previous, case.version
            if case.documents.count() >= MAX_DOCUMENTS_PER_CASE:
                raise DomainError("BAD_REQUEST", "Для заявки достигнут лимит документов.")
            document = VerificationDocument.objects.create(
                id=document_id,
                case=case,
                requirement_id=requirement_id,
                content_type=content_type,
                size_bytes=len(data),
                digest=digest,
            )
            case.version += 1
            case.save(update_fields=["version", "updated_at"])
            _record_transition(case, user, command="document_uploaded")
        retained = True
        return document, case.version
    except OSError as exc:
        raise DomainError(
            "PROVIDER_UNAVAILABLE",
            "Защищённое хранилище документов недоступно.",
            status_code=503,
            retryable=True,
        ) from exc
    finally:
        if created and not retained:
            with suppress(OSError):
                remove_private_file(root, document_id)


def open_document(document):
    try:
        stream = open_private_file(
            _local_root(),
            document.pk,
            expected_size=document.size_bytes,
            expected_digest=document.digest,
            maximum=MAX_KYC_BYTES,
        )
        try:
            scan_if_configured(stream.read())
            stream.seek(0)
        except DomainError as exc:
            stream.close()
            if exc.error_code == "FILE_REJECTED":
                raise OSError("Stored document did not pass inspection") from exc
            raise
        except Exception:
            stream.close()
            raise
        return stream
    except OSError as exc:
        raise DomainError(
            "PROVIDER_UNAVAILABLE",
            "Защищённый документ недоступен.",
            status_code=503,
            retryable=True,
        ) from exc
