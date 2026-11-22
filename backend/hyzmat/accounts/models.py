from uuid import uuid4

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models
from django.db.models import Q
from django.utils import timezone

from .phones import normalize_phone


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, phone: str, password: str | None = None, **extra_fields):
        user = self.model(phone=normalize_phone(phone), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user


class User(AbstractBaseUser):
    class Locale(models.TextChoices):
        RU = "ru", "Russian"
        TK = "tk", "Turkmen"

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        SUSPENDED = "SUSPENDED", "Suspended"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    phone = models.CharField(max_length=16, unique=True)
    locale = models.CharField(max_length=2, choices=Locale, default=Locale.RU)
    status = models.CharField(max_length=12, choices=Status, default=Status.ACTIVE)
    phone_verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    USERNAME_FIELD = "phone"
    objects = UserManager()

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=Q(phone__regex=r"^\+[1-9][0-9]{1,14}$"),
                name="accounts_user_phone_e164",
            ),
            models.CheckConstraint(
                condition=Q(locale__in=["ru", "tk"]), name="accounts_user_locale"
            ),
            models.CheckConstraint(
                condition=Q(status__in=["ACTIVE", "SUSPENDED"]), name="accounts_user_status"
            ),
        )

    @property
    def is_active(self) -> bool:
        return self.status == self.Status.ACTIVE

    def __str__(self) -> str:
        return str(self.pk)


class Device(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="devices")
    installation_id = models.UUIDField()
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    last_seen_at = models.DateTimeField(default=timezone.now)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("user", "installation_id"), name="accounts_user_installation_unique"
            ),
        )
        indexes = (models.Index(fields=("user", "created_at", "id")),)

    def __str__(self) -> str:
        return str(self.pk)


class AuthSession(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="auth_sessions")
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    access_digest = models.CharField(max_length=64, unique=True)
    access_expires_at = models.DateTimeField()

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("device",),
                condition=Q(revoked_at__isnull=True),
                name="accounts_one_current_device_session",
            ),
        )

    def __str__(self) -> str:
        return str(self.pk)


class RefreshTokenFamily(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    session = models.OneToOneField(
        AuthSession, on_delete=models.CASCADE, related_name="refresh_family"
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_reason = models.CharField(max_length=32, blank=True)

    def __str__(self) -> str:
        return str(self.pk)


class RefreshToken(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    family = models.ForeignKey(RefreshTokenFamily, on_delete=models.CASCADE, related_name="tokens")
    digest = models.CharField(max_length=64, unique=True)
    issued_at = models.DateTimeField(default=timezone.now, editable=False)
    spent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("family",),
                condition=Q(spent_at__isnull=True),
                name="accounts_one_current_refresh_token",
            ),
        )

    def __str__(self) -> str:
        return str(self.pk)


class PhoneChangeRequest(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    session = models.ForeignKey(AuthSession, on_delete=models.CASCADE, related_name="phone_changes")
    idempotency_digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    expires_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True, blank=True)
    notice_sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("session", "idempotency_digest"), name="accounts_change_idempotency_unique"
            ),
        )

    def __str__(self) -> str:
        return str(self.pk)


class OtpChallenge(models.Model):
    class Purpose(models.TextChoices):
        SIGN_IN = "SIGN_IN", "Sign in"
        CHANGE_CURRENT = "CHANGE_CURRENT", "Confirm current phone"
        CHANGE_NEW = "CHANGE_NEW", "Confirm new phone"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    phone = models.CharField(max_length=16)
    installation_id = models.UUIDField()
    ip_digest = models.CharField(max_length=64)
    idempotency_digest = models.CharField(max_length=64, blank=True)
    purpose = models.CharField(max_length=20, choices=Purpose, default=Purpose.SIGN_IN)
    phone_change = models.ForeignKey(
        PhoneChangeRequest,
        on_delete=models.CASCADE,
        related_name="challenges",
        null=True,
        blank=True,
    )
    code_digest = models.CharField(max_length=64)
    requires_manual_release = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField()
    dispatched_at = models.DateTimeField(null=True, blank=True)
    delivery_failed_at = models.DateTimeField(null=True, blank=True)
    consumed_at = models.DateTimeField(null=True, blank=True)
    invalidated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("installation_id", "idempotency_digest"),
                condition=Q(purpose="SIGN_IN"),
                name="accounts_otp_idempotency_unique",
            ),
            models.UniqueConstraint(
                fields=("phone_change", "purpose"),
                condition=Q(phone_change__isnull=False),
                name="accounts_otp_change_purpose_unique",
            ),
            models.CheckConstraint(
                condition=Q(purpose="SIGN_IN", phone_change__isnull=True)
                | Q(purpose__in=["CHANGE_CURRENT", "CHANGE_NEW"], phone_change__isnull=False),
                name="accounts_otp_change_consistency",
            ),
            models.CheckConstraint(
                condition=Q(requires_manual_release=False) | Q(purpose="SIGN_IN"),
                name="accounts_manual_otp_signin_only",
            ),
        )
        indexes = (
            models.Index(fields=("phone", "created_at")),
            models.Index(fields=("installation_id", "created_at")),
            models.Index(fields=("ip_digest", "created_at")),
        )

    def __str__(self) -> str:
        return str(self.pk)


class ManualOtpRequest(models.Model):
    challenge = models.OneToOneField(
        OtpChallenge, primary_key=True, on_delete=models.CASCADE, related_name="manual_request"
    )
    recipient = models.ForeignKey(User, on_delete=models.CASCADE, related_name="+")
    operator = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="+", null=True, blank=True
    )
    released_at = models.DateTimeField(null=True, blank=True)
    verification_reference = models.UUIDField(null=True, unique=True)
    operator_sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=(
                    Q(
                        operator__isnull=True,
                        released_at__isnull=True,
                        verification_reference__isnull=True,
                    )
                    | Q(
                        operator__isnull=False,
                        released_at__isnull=False,
                        verification_reference__isnull=False,
                    )
                )
                & ~Q(operator=models.F("recipient")),
                name="accounts_manual_otp_release_shape",
            ),
            models.CheckConstraint(
                condition=Q(operator_sent_at__isnull=True) | (
                    Q(released_at__isnull=False) & Q(operator_sent_at__gte=models.F("released_at"))
                ),
                name="accounts_manual_sent_after_release",
            ),
        )
        indexes = (models.Index(fields=("operator", "released_at")),)

    def __str__(self) -> str:
        return str(self.pk)
