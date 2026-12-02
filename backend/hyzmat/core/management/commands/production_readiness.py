import json

from django.conf import settings
from django.core.management import BaseCommand, CommandError

from hyzmat.geo.models import City, ServiceArea
from hyzmat.geo.services import launched_cities


class Command(BaseCommand):
    help = ("Fail-closed launch gate for known configuration blockers; "
            "external acceptance is still required.")

    def add_arguments(self, parser):
        parser.add_argument("--require-routing", action="store_true")
        parser.add_argument("--require-launched-cities", action="store_true")
        parser.add_argument("--require-taxi", action="store_true")
        parser.add_argument("--require-private-files", action="store_true")

    def handle(self, *args, **options):
        checks = {
            "production_environment": settings.PRODUCTION,
            "admin_mfa_key": bool(settings.ADMIN_MFA_KEY),
            "sms_delivery_configured": settings.HYZMAT_SMS_BACKEND == "http" or (
                settings.HYZMAT_SMS_BACKEND == "manual_operator" and settings.HYZMAT_MANUAL_SMS_ACK_RISK
            ),
            "explicit_trusted_ingress": bool(settings.HYZMAT_TRUSTED_PROXY_CIDRS),
            "no_local_private_files": not any(getattr(settings, f"HYZMAT_{name}_LOCAL_STORAGE")
                for name in ("KYC", "COMMUNICATIONS", "CASE_EVIDENCE", "JOBS_CV")),
        }
        if settings.HYZMAT_SMS_BACKEND == "manual_operator":
            from django.utils import timezone
            from django.db.models import Q
            from hyzmat.access_control.models import Action, Role, RoleGrant
            now = timezone.now()
            checks["active_sms_operator"] = RoleGrant.objects.filter(
                user__status="ACTIVE", role__in=[Role.SUPER_ADMIN, Role.SUPPORT],
                permissions__code=Action.MANUAL_OTP_HANDOFF,
                scope__region_id__isnull=True, scope__category_id__isnull=True,
                starts_at__lte=now, revoked_at__isnull=True,
            ).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now)).exists()
        if options["require_routing"]:
            checks["routing_configured"] = settings.HYZMAT_ROUTING_BACKEND == "osrm"
            checks["geocoder_configured"] = bool(settings.HYZMAT_NOMINATIM_URL)
            checks["map_tiles_configured"] = bool(settings.HYZMAT_MAP_TILE_URL_TEMPLATE)
        if options["require_launched_cities"]:
            for code in ("ashgabat", "turkmenabat"):
                city = launched_cities().filter(code=code).first()
                checks[f"{code}_launched_with_boundary"] = bool(city and ServiceArea.objects.filter(
                    city=city, is_active=True, boundary__isnull=False).exists())
        else:
            checks["launch_city_drafts_exist"] = City.objects.filter(
                code__in=("ashgabat", "turkmenabat")).count() == 2
        if options["require_taxi"]:
            from hyzmat.catalog.models import Category, Workflow
            from hyzmat.catalog.services import category_available
            from hyzmat.taxi.pricing import current_tariff
            from hyzmat.taxi.pricing_math import FareRules

            checks["server_quote_required"] = settings.HYZMAT_TAXI_REQUIRE_QUOTE
            for code in ("ashgabat", "turkmenabat"):
                city = City.objects.filter(code=code).first()
                eligible = []
                if city:
                    for category in Category.objects.filter(workflow=Workflow.TAXI, is_published=True):
                        if not category_available(category.pk, city_id=city.pk):
                            continue
                        tariff = current_tariff(city.pk, category.pk)
                        valid = bool(tariff and tariff.enabled)
                        if valid:
                            try:
                                FareRules(**tariff.rules)
                            except (TypeError, ValueError):
                                valid = False
                        eligible.append(valid)
                checks[f"{code}_approved_taxi_tariffs"] = bool(eligible) and all(eligible)
        if options["require_private_files"]:
            checks["private_volume_configured"] = settings.HYZMAT_PRIVATE_FILES_BACKEND == "private_volume"
            checks["private_images_configured"] = settings.HYZMAT_PRIVATE_IMAGES_BACKEND == "postgres"
            checks["scanner_configured"] = bool(settings.HYZMAT_PRIVATE_FILES_CLAMD_HOST
                or settings.HYZMAT_PRIVATE_FILES_CLAMD_SOCKET or settings.HYZMAT_PRIVATE_FILES_CLAMD_LOOPBACK_PORT)
        self.stdout.write(json.dumps({"checks": checks, "external_acceptance": "NOT_RUN",
            "required_external_evidence": ["SMS on local SIMs", "route field survey", "private file pipeline",
                "mobile devices/push/TURN", "load/security tests", "encrypted offsite backup and restore",
                "local legal/operator review"]}, ensure_ascii=False, indent=2))
        if not all(checks.values()):
            raise CommandError(("Launch configuration has blockers. Read external acceptance "
                 "requirements even after checks pass."))
