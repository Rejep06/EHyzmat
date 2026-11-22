import hashlib
import time
from datetime import timedelta
from io import BytesIO

from django.conf import settings
from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone
from PIL import Image, ImageOps
from redis.exceptions import RedisError
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted
from hyzmat.core.errors import DomainError
from hyzmat.integrations.private_files import scan_if_configured, verify_private_content

from .models import Attachment

MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 16_000_000
MAX_ORDER_PHOTOS = 5
PENDING_UPLOAD_TTL = timedelta(hours=24)
CONTENT_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png"}


def require_local_storage():
    from hyzmat.integrations.private_files import private_images_enabled

    if private_images_enabled():
        return
    if settings.ENVIRONMENT not in {"development", "test"} or not getattr(
        settings, "HYZMAT_COMMUNICATIONS_LOCAL_STORAGE", False
    ):
        raise DomainError(
            "PROVIDER_UNAVAILABLE",
            "Хранилище фотографий недоступно.",
            status_code=503,
            retryable=True,
        )


def _check_size(size):
    if size > MAX_BYTES:
        raise DomainError("PAYLOAD_TOO_LARGE", "Размер файла превышает 5 МиБ.", status_code=413)


def _normalize(upload):
    _check_size(upload.size)
    data = upload.read(MAX_BYTES + 1)
    _check_size(len(data))
    formats = tuple(CONTENT_TYPES)
    try:
        with Image.open(BytesIO(data), formats=formats) as image:
            image_format = image.format
            content_type = CONTENT_TYPES[image_format]
            if (
                upload.content_type != content_type
                or image.width * image.height > MAX_PIXELS
                or getattr(image, "is_animated", False)
            ):
                raise ValueError("Unsupported image")
            image.verify()

        with Image.open(BytesIO(data), formats=formats) as image:
            image = ImageOps.exif_transpose(image).convert("RGB")
            normalized = Image.new("RGB", image.size)
            normalized.paste(image)
            output = BytesIO()
            normalized.save(output, format=image_format)
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError) as exc:
        raise DomainError("BAD_REQUEST", "Требуется корректное изображение JPEG или PNG.") from exc
    _check_size(output.getbuffer().nbytes)
    scan_if_configured(data)
    return content_type, output.getvalue()


def throttle_upload(user):
    key = f"communications-upload:{user.pk}:{int(time.time()) // 60}"
    try:
        count = 1 if cache.add(key, 1, timeout=120) else cache.incr(key)
    except (OSError, RedisError, ValueError) as exc:
        raise DomainError(
            "PROVIDER_UNAVAILABLE",
            "Загрузка фотографий временно недоступна.",
            status_code=503,
            retryable=True,
        ) from exc
    if count > 8:
        raise DomainError(
            "RATE_LIMITED", "Превышен лимит загрузок.", status_code=429, retryable=True
        )


def create_upload(user, client_upload_id, upload):
    require_local_storage()
    if is_restricted(user, "uploads.create"):
        raise DomainError("FORBIDDEN_SCOPE", "Загрузка фотографий недоступна.", status_code=403)

    content_type, content = _normalize(upload)
    digest = hashlib.sha256(content).hexdigest()
    attachment, created = Attachment.objects.defer("local_content").get_or_create(
        owner=user,
        client_upload_id=client_upload_id,
        defaults={
            "content_type": content_type,
            "size_bytes": len(content),
            "digest": digest,
            "local_content": content,
            "expires_at": timezone.now() + PENDING_UPLOAD_TTL,
        },
    )
    if attachment.digest != digest:
        raise DomainError(
            "IDEMPOTENCY_CONFLICT",
            "Этот идентификатор уже использован для другой фотографии.",
            status_code=409,
        )
    return attachment, created


def _lock_pending_photos(user, attachment_ids):
    require_local_storage()
    rows = list(
        Attachment.objects.defer("local_content")
        .select_for_update()
        .filter(
            owner=user,
            pk__in=attachment_ids,
            order__isnull=True,
            message__isnull=True,
            expires_at__gt=timezone.now(),
        )
        .order_by("pk")
    )
    if len(rows) != len(attachment_ids):
        raise NotFound()
    return rows


def attach_order_photos(order, user, attachment_ids):
    if not attachment_ids:
        return
    if len(attachment_ids) > MAX_ORDER_PHOTOS or len(set(attachment_ids)) != len(attachment_ids):
        raise DomainError("BAD_REQUEST", "Укажите не более пяти различных фотографий.")
    if order.client_id != user.pk or is_restricted(
        user, "uploads.create", region_id=order.city.region_id, category_id=order.category_id
    ):
        raise NotFound()
    photos = _lock_pending_photos(user, attachment_ids)
    Attachment.objects.filter(pk__in=[photo.pk for photo in photos]).update(order=order)


def attach_message_photo(message, user, attachment_id):
    if attachment_id is None:
        return
    photo = _lock_pending_photos(user, [attachment_id])[0]
    photo.message = message
    photo.save(update_fields=["message"])


def _can_read_order_photo(order, user):
    from .services import accessible_conversations

    return not is_restricted(
        user, "uploads.read", region_id=order.city.region_id, category_id=order.category_id
    ) and (
        order.client_id == user.pk
        or accessible_conversations(user)
        .filter(assignment__order=order, assignment__released_at__isnull=True)
        .exists()
    )


def list_order_photos(order, user):
    queryset = (
        Attachment.objects.defer("local_content").filter(order=order).order_by("created_at", "pk")
    )
    return queryset if _can_read_order_photo(order, user) else queryset.none()


def downloadable_photo(user, attachment_id):
    from .services import accessible_conversations

    photo = (
        Attachment.objects.defer("local_content")
        .select_related("order__city", "message__conversation__assignment__order__city")
        .filter(pk=attachment_id)
        .filter(
            Q(order__isnull=False)
            | Q(message__isnull=False)
            | Q(owner=user, expires_at__gt=timezone.now())
        )
        .first()
    )
    if photo is None:
        raise NotFound()
    if photo.order_id and not _can_read_order_photo(photo.order, user):
        raise NotFound()
    if photo.message_id:
        conversation = photo.message.conversation
        order = conversation.assignment.order
        if (
            is_restricted(
                user, "uploads.read", region_id=order.city.region_id, category_id=order.category_id
            )
            or not accessible_conversations(user).filter(pk=conversation.pk).exists()
        ):
            raise NotFound()
    if is_restricted(user, "uploads.read"):
        raise NotFound()
    require_local_storage()
    try:
        verify_private_content(
            photo.local_content, expected_size=photo.size_bytes, expected_digest=photo.digest
        )
    except OSError as exc:
        raise DomainError(
            "PROVIDER_UNAVAILABLE",
            "Защищённая фотография недоступна.",
            status_code=503,
            retryable=True,
        ) from exc
    return photo
