from django.conf import settings
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.access_control.views import AdminView
from hyzmat.billing.policy import effective_flags
from hyzmat.payments.providers import live_payments_available


def launch_configuration():
    flags = effective_flags()
    manual = settings.HYZMAT_SMS_BACKEND == "manual_operator"
    return {
        "sms_mode": "operator" if manual else "provider" if settings.HYZMAT_SMS_BACKEND == "http" else "unavailable",
        "sms_notice": ("Код отправит оператор с телефона. Дождитесь SMS; если код истёк, запросите новый."
                       if manual else "Код будет отправлен по SMS."
                       if settings.HYZMAT_SMS_BACKEND == "http" else "SMS-вход временно недоступен."),
        "subscription_mode": "paid" if flags["executor_paid_access_enforced"] else "free",
        "online_payments_available": live_payments_available(),
        "insurance_available": settings.HYZMAT_INSURANCE_BACKEND not in {"disabled", "test"},
        "map_tiles_configured": bool(settings.HYZMAT_MAP_TILE_URL_TEMPLATE),
        "address_search_configured": bool(settings.HYZMAT_NOMINATIM_URL),
        "routing_configured": settings.HYZMAT_ROUTING_BACKEND == "osrm",
        "release": "12.0.0",
    }


class PublicLaunchConfig(APIView):
    schema = None
    authentication_classes = ()
    permission_classes = (AllowAny,)

    def get(self, request):
        return Response(launch_configuration(), headers={"Cache-Control": "no-store"})


class AdminLaunchConfig(AdminView):
    schema = None

    def get(self, request):
        return Response(launch_configuration(), headers={"Cache-Control": "no-store, private"})
