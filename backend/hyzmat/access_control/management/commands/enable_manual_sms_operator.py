"""Explicit audited opt-in, separate from bootstrap/recover."""
import sys
from getpass import getpass

from django.core.management import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from hyzmat.accounts.phones import normalize_phone
from hyzmat.audit.models import AdminAction
from hyzmat.audit.services import record_event
from hyzmat.access_control.models import Action, Permission, Role, RoleGrant


class Command(BaseCommand):
    help = "Grant manual SMS handoff to one existing global owner/support operator."

    @transaction.atomic
    def handle(self, *args, **options):
        if not sys.stdin.isatty():
            raise CommandError("Use a trusted interactive terminal, without -T.")
        try:
            phone = normalize_phone(getpass("Existing operator phone: "))
        except ValueError as exc:
            raise CommandError("Invalid phone.") from exc
        now = timezone.now()
        grants = list(RoleGrant.objects.select_for_update().filter(
            user__phone=phone, user__status="ACTIVE", role__in=[Role.SUPER_ADMIN, Role.SUPPORT],
            scope__region_id__isnull=True, scope__category_id__isnull=True,
            revoked_at__isnull=True, starts_at__lte=now,
        ))
        grants = [g for g in grants if g.expires_at is None or g.expires_at > now]
        if len(grants) != 1:
            raise CommandError("Expected one active global SUPER_ADMIN or SUPPORT grant.")
        reason = input("Audit reason (5–500 characters): ").strip()
        if not 5 <= len(reason) <= 500:
            raise CommandError("A meaningful reason is required.")
        if input("Type ENABLE to allow this operator to reveal customer sign-in codes: ") != "ENABLE":
            raise CommandError("Cancelled.")
        permission, _ = Permission.objects.get_or_create(code=Action.MANUAL_OTP_HANDOFF)
        grants[0].permissions.add(permission)
        event = record_event("auth.manual_otp.operator.enable", "RoleGrant", grants[0].pk)
        AdminAction.objects.create(event=event, reason=reason)
        self.stdout.write(self.style.SUCCESS("Manual SMS permission enabled. Reopen the admin session."))
