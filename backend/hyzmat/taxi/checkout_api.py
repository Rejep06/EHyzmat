"""Additive Stage 11 API, described in contracts/taxi-checkout-openapi.json."""
import json
from pathlib import Path
from functools import lru_cache

from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from hyzmat.access_control.authentication import AdminSessionAuthentication, require_recent_mfa
from hyzmat.access_control.authorization import require_permission
from hyzmat.audit.services import record_admin_action
from hyzmat.catalog.models import Category, PricingModel, Workflow
from hyzmat.geo.api import enforce_geo_limit
from hyzmat.geo.http import command_key, versioned_response
from hyzmat.geo.models import City
from hyzmat.orders.api_http import receipt
from hyzmat.orders.queries import get_visible_order
from hyzmat.orders.serializers import OrderInputSerializer, TaxiDetailInputSerializer, TaxiPointInputSerializer, AmountMinorField

from . import pricing
from .pricing_math import FareRules


class QuoteInput(OrderInputSerializer):
    city_id = serializers.UUIDField()
    category_id = serializers.UUIDField()
    pickup = TaxiPointInputSerializer()
    dropoff = TaxiPointInputSerializer()


class OptionalTermsInput(OrderInputSerializer):
    amount_minor = AmountMinorField(required=False)
    currency = serializers.ChoiceField(choices=("TMT",), default="TMT")


class BookingInput(OrderInputSerializer):
    city_id = serializers.UUIDField()
    category_id = serializers.UUIDField()
    service_area_id = serializers.UUIDField(required=False, allow_null=True)
    quote_id = serializers.UUIDField()
    ride_mode = serializers.ChoiceField(choices=("URGENT", "STANDARD"), default="URGENT")
    detail = TaxiDetailInputSerializer()
    terms = OptionalTermsInput(required=False, default=dict)
    custom_fields = serializers.DictField(required=False, default=dict)


class TariffInput(OrderInputSerializer):
    enabled = serializers.BooleanField()
    rules = serializers.DictField()
    reason = serializers.CharField(min_length=5, max_length=500)

    def validate_rules(self, value):
        try:
            return FareRules(**value).to_dict()
        except (ValueError, TypeError) as error:
            raise serializers.ValidationError(str(error)) from None


class QuoteView(APIView):
    @extend_schema(exclude=True)
    def post(self, request):
        enforce_geo_limit(request.user, "taxi-quote")
        data = QuoteInput(data=request.data)
        data.is_valid(raise_exception=True)
        return Response(pricing.create_quote(actor=request.user, **data.validated_data),
                        status=201, headers={"Cache-Control": "no-store"})


@transaction.atomic
def book_taxi(*, actor, key, data):
    from hyzmat.orders import commands

    created = commands.create(actor=actor, idempotency_key=key, workflow=Workflow.TAXI,
        pricing_model=PricingModel.FIXED, **data)
    # No network calls occur here. Both receipts, quote consumption, draft, and search
    # commit together. Retrying the same key returns the same publish receipt.
    return commands.publish(created.order_id, actor=actor, expected_version=created.status_version,
                            idempotency_key=key)


class BookingView(APIView):
    @extend_schema(exclude=True)
    def post(self, request):
        data = BookingInput(data=request.data)
        data.is_valid(raise_exception=True)
        result = book_taxi(actor=request.user, key=str(command_key(request)), data=data.validated_data)
        response = receipt(result, status=201)
        response["Cache-Control"] = "no-store"
        return response


class CheckoutView(APIView):
    @extend_schema(exclude=True)
    def get(self, request, order_id):
        order = get_visible_order(order_id, request.user)
        if order.workflow != Workflow.TAXI:
            raise NotFound()
        # No coordinates/phone numbers are added here; original participant policies still apply.
        return Response({"order_id": order.pk, "status": order.status, "status_version": order.status_version,
                         **pricing.timing_projection(order)}, headers={"Cache-Control": "no-store"})


def tariff_payload(tariff):
    if tariff is None:
        return None
    return {"id": tariff.pk, "version": tariff.version, "city_id": tariff.city_id,
        "category_id": tariff.category_id, "enabled": tariff.enabled, "rules": tariff.rules,
        "reason": tariff.reason, "created_at": tariff.created_at}


def managed_scope(request, city_id, category_id):
    city = get_object_or_404(City, pk=city_id)
    category = get_object_or_404(Category.objects.select_related("current_config"), pk=category_id, workflow=Workflow.TAXI)
    require_permission(request.user, "catalog.categories.manage", region_id=city.region_id, category_id=category.pk)
    return city, category


class AdminTariffView(APIView):
    authentication_classes = (AdminSessionAuthentication,)

    @extend_schema(exclude=True)
    def get(self, request, city_id, category_id):
        managed_scope(request, city_id, category_id)
        current = pricing.current_tariff(city_id, category_id)
        history = pricing.TaxiTariff.objects.filter(city_id=city_id, category_id=category_id)[:20]
        response = versioned_response({"current": tariff_payload(current), "history": [tariff_payload(row) for row in history]},
                                      current.version if current else 0)
        response["Cache-Control"] = "no-store"
        return response

    @extend_schema(exclude=True)
    @transaction.atomic
    def post(self, request, city_id, category_id):
        city, category = managed_scope(request, city_id, category_id)
        require_recent_mfa(request)
        data = TariffInput(data=request.data)
        data.is_valid(raise_exception=True)
        tariff, replayed = pricing.revise_tariff(city=city, category=category, actor=request.user,
            key=command_key(request), expected_version=request.headers.get("If-Match"), **data.validated_data)
        if not replayed:
            record_admin_action(request, "taxi.tariff.revise", "taxi.taxitariff", tariff.pk, tariff.reason)
        response = versioned_response({"tariff": tariff_payload(tariff), "replayed": replayed}, tariff.version, status=201)
        response["Cache-Control"] = "no-store"
        return response


class AdminCheckoutView(APIView):
    authentication_classes = (AdminSessionAuthentication,)

    @extend_schema(exclude=True)
    def get(self, request, order_id):
        from hyzmat.orders.admin_views import _scoped_order
        order = _scoped_order(request, order_id)
        if order.workflow != Workflow.TAXI:
            raise NotFound()
        return Response({"order_id": order.pk, "status": order.status, "status_version": order.status_version,
                         **pricing.timing_projection(order)}, headers={"Cache-Control": "no-store"})


@lru_cache(maxsize=1)
def checkout_contract():
    return json.loads(Path(__file__).with_name("checkout-openapi.json").read_text(encoding="utf-8"))


class CheckoutContractView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(exclude=True)
    def get(self, request):
        return Response(checkout_contract())
