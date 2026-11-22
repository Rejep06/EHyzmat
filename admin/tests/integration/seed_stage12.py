"""Fresh, dedicated Stage12 fixture only. Never seed production or a manual-owner DB."""
import json
import os
import secrets
from pathlib import Path

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import transaction

from hyzmat.access_control.credentials import totp_for_nonce
from hyzmat.access_control.models import Action, AdminCredential, Permission, Role, RoleGrant, Scope
from hyzmat.accounts.models import User


@transaction.atomic
def seed():
    if settings.ENVIRONMENT != "test" or not settings.DATABASES["default"]["NAME"].startswith("hyzmat_admin_e2e"):
        raise RuntimeError("Use a disposable test DB named hyzmat_admin_e2e... only.")
    if settings.HYZMAT_SMS_BACKEND != "manual_operator":
        raise RuntimeError("Stage12 fixture requires manual_operator and risk acknowledgement.")
    path = Path(os.environ["ADMIN_E2E_FIXTURE"])
    if path.exists():
        raise RuntimeError("Fixture exists; use a NEW database and fixture, not an overwrite.")
    actors = {}
    for label, phone, actions in (
        ("stage12_operator", "+99365123881", (Action.MANUAL_OTP_HANDOFF,)),
        ("stage12_map", "+99365123882", ("geo.territories.manage",)),
        ("stage12_free", "+99365123883", ("billing.configure",)),
    ):
        if User.objects.filter(phone=phone).exists():
            raise RuntimeError("Synthetic actors already exist; use a fresh database.")
        user = User.objects.create_user(phone=phone)
        scope, _ = Scope.objects.get_or_create(region_id=None, category_id=None)
        role = Role.SUPER_ADMIN if label == "stage12_free" else Role.SUPPORT
        grant = RoleGrant.objects.create(user=user, role=role, scope=scope)
        for code in actions:
            permission, _ = Permission.objects.get_or_create(code=code)
            grant.permissions.add(permission)
        password = secrets.token_urlsafe(32)
        credential = AdminCredential.objects.create(user=user, password_hash=make_password(password))
        actors[label] = {"id": str(user.pk), "phone": phone, "password": password,
                         "totp_secret": totp_for_nonce(credential.mfa_nonce).secret,
                         "grant_ids": [str(grant.pk)]}
    payload = {"actors": actors, "customer_phone": "+99365123884",
               "database": settings.DATABASES["default"]["NAME"], "stage": 12}
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(payload, stream)
    print("Created private synthetic Stage12 fixture. No phone, password or MFA value printed.")


seed()
