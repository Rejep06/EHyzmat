import sys
from getpass import getpass
from uuid import uuid4

from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError
from django.core.management import BaseCommand, CommandError
from django.db import IntegrityError, transaction

from hyzmat.accounts.phones import normalize_phone
from hyzmat.audit.models import AdminAction
from hyzmat.audit.services import record_event
from hyzmat.core.errors import DomainError

from ...authorization import has_active_staff_grant
from ...credentials import matching_totp_step, totp_for_nonce
from ...models import OWNER_BOOTSTRAP_ACTIONS, AdminCredential, Permission, Role, RoleGrant, Scope


class Command(BaseCommand):
    help = "Configure administrator password and TOTP from a trusted interactive terminal."

    def add_arguments(self, parser):
        parser.add_argument("operation", choices=("bootstrap", "provision", "recover"))

    def handle(self, *args, **options):
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise CommandError("A trusted interactive terminal is required.")
        operation = options["operation"]
        users = get_user_model().objects
        try:
            phone = normalize_phone(getpass("Administrator phone in E.164: "))
        except ValueError as exc:
            raise CommandError("Invalid phone number.") from exc
        user = users.filter(phone=phone).first()

        if operation == "bootstrap":
            if RoleGrant.objects.filter(role=Role.SUPER_ADMIN).exists():
                raise CommandError("The owner is already provisioned.")
        elif user is None or not has_active_staff_grant(user):
            raise CommandError("The account needs an active staff grant.")
        if user is not None and not user.is_active:
            raise CommandError("The account is inactive.")

        password = getpass("New admin password: ")
        if password != getpass("Repeat new admin password: "):
            raise CommandError("Passwords do not match.")
        if not 14 <= len(password) <= 256:
            raise CommandError("Admin passwords must be 14–256 characters.")
        try:
            password_validation.validate_password(password, user)
        except ValidationError as exc:
            raise CommandError("Choose a stronger password.") from exc
        reason = input("Operational reason for audit: ").strip()
        if not 1 <= len(reason) <= 500:
            raise CommandError("An audit reason of 1–500 characters is required.")

        nonce = uuid4()
        try:
            generator = totp_for_nonce(nonce)
        except DomainError as exc:
            raise CommandError("Configure the admin MFA master key first.") from exc
        self.stdout.write("Enter this URI on a trusted authenticator. Do not store it in logs.")
        self.stdout.write(generator.provisioning_uri(name="Admin", issuer_name="Hyzmat"))
        step = matching_totp_step(nonce, getpass("Current code from authenticator: ").strip())
        if step is None:
            raise CommandError("The authenticator code could not be verified.")
        password_hash = make_password(password)

        try:
            with transaction.atomic():
                user, _ = users.get_or_create(
                    phone=phone, defaults={"password": make_password(None)}
                )
                user = users.select_for_update().get(pk=user.pk)
                if not user.is_active:
                    raise CommandError("The account is inactive.")
                if operation == "bootstrap":
                    self.bootstrap_owner(user, reason)
                elif not has_active_staff_grant(user):
                    raise CommandError("The account needs an active staff grant.")
                self.save_credential(user, operation, password_hash, nonce, step)
                event = record_event(f"admin.credential.{operation}", "User", user.id)
                AdminAction.objects.create(event=event, reason=reason)
        except IntegrityError as exc:
            raise CommandError(
                "Concurrent provisioning conflict. Inspect the current owner."
            ) from exc
        self.stdout.write(self.style.SUCCESS("Administrator credentials configured."))

    def bootstrap_owner(self, user, reason):
        if RoleGrant.objects.filter(role=Role.SUPER_ADMIN).exists():
            raise CommandError("The owner is already provisioned.")
        scope, _ = Scope.objects.get_or_create(region_id=None, category_id=None)
        grant = RoleGrant.objects.create(
            user=user, role=Role.SUPER_ADMIN, scope=scope, reason=reason
        )
        grant.permissions.add(
            *(Permission.objects.get_or_create(code=code)[0] for code in OWNER_BOOTSTRAP_ACTIONS)
        )

    def save_credential(self, user, operation, password_hash, nonce, step):
        credential = AdminCredential.objects.filter(user=user).first()
        if operation != "recover" and credential is not None:
            raise CommandError("The credential already exists. Use recover to rotate it.")
        if operation == "recover" and credential is None:
            raise CommandError("The credential does not exist. Use provision.")
        if credential is None:
            credential = AdminCredential(user=user)
        else:
            credential.generation += 1
        credential.password_hash = password_hash
        credential.mfa_nonce = nonce
        credential.last_totp_step = step
        credential.save()
