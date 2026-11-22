"""Versioned tariffs and single-use, owner-bound road quotes."""
from datetime import timedelta
from hashlib import sha256
import json

from django.conf import settings
from django.contrib.gis.geos import Point
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.catalog.models import Category, Workflow
from hyzmat.core.errors import DomainError
from hyzmat.geo.models import City, ServiceArea
from hyzmat.geo.providers import Coordinate, GeoFailure
from hyzmat.geo import runtime

from .pricing_math import FareRules, calculate_fare, route_signature, validate_offer
from .pricing_models import TaxiQuote, TaxiTariff


def current_tariff(city_id, category_id):
    return TaxiTariff.objects.filter(city_id=city_id, category_id=category_id).first()


def require_tariff(city_id, category_id):
    tariff = current_tariff(city_id, category_id)
    if tariff is None or not tariff.enabled:
        raise DomainError("TAXI_TARIFF_UNAVAILABLE", "В этом городе пока нет действующего тарифа такси.", status_code=409)
    return tariff


@transaction.atomic
def revise_tariff(*, city, category, actor, key, expected_version, enabled, rules, reason):
    City.objects.select_for_update().get(pk=city.pk)
    if category.workflow != Workflow.TAXI:
        raise NotFound()
    try:
        validated = FareRules(**rules).to_dict()
    except (TypeError, ValueError) as error:
        raise DomainError("BAD_REQUEST", str(error)) from None
    fingerprint = sha256(json.dumps([expected_version, enabled, validated, reason], sort_keys=True).encode()).hexdigest()
    previous = TaxiTariff.objects.filter(city=city, category=category, created_by=actor, command_key=key).first()
    if previous is not None:
        if previous.command_fingerprint != fingerprint:
            raise DomainError("IDEMPOTENCY_CONFLICT", "Ключ уже использован с другими параметрами.", status_code=409)
        return previous, True
    current = current_tariff(city.pk, category.pk)
    version = current.version if current else 0
    if expected_version != f'"{version}"':
        raise DomainError("STALE_VERSION", "Обновите тариф перед сохранением.", status_code=412, fields={"version": version})
    if enabled:
        config = category.current_config
        if config is None or not {"FIRST_AVAILABLE", "BIDDING"}.issubset(config.assignment_modes):
            raise DomainError("BAD_REQUEST", "Для такси включите FIRST_AVAILABLE и BIDDING в политике категории.")
    return TaxiTariff.objects.create(city=city, category=category, version=version + 1, enabled=enabled,
        rules=validated, reason=reason, created_by=actor, command_key=key, command_fingerprint=fingerprint), False


def assert_coverage(city_id, pickup, dropoff, *, service_area_id=None):
    areas = ServiceArea.objects.filter(city_id=city_id, is_active=True, boundary__isnull=False)
    for name, value in (("pickup", pickup), ("dropoff", dropoff)):
        try:
            coordinate = Coordinate(value["latitude"], value["longitude"])
            point = Point(coordinate.longitude, coordinate.latitude, srid=4326)
        except (KeyError, ValueError, TypeError):
            raise DomainError("BAD_REQUEST", "Выберите обе точки на карте.") from None
        queryset = areas.filter(boundary__covers=point)
        if name == "pickup" and service_area_id is not None:
            queryset = queryset.filter(pk=service_area_id)
        if not queryset.exists():
            raise DomainError("OUTSIDE_SERVICE_AREA", "Точка находится вне утверждённой зоны обслуживания города.",
                              status_code=422, fields={name: "outside_service_area"})


def create_quote(*, actor, city_id, category_id, pickup, dropoff):
    from hyzmat.orders.commands import _ensure_create_access
    city = City.objects.filter(pk=city_id).first()
    category = Category.objects.select_related("current_config").filter(pk=category_id, workflow=Workflow.TAXI).first()
    if city is None or category is None:
        raise NotFound()
    _ensure_create_access(actor, city, category)
    try:
        signature = route_signature(city.pk, category.pk, pickup, dropoff)
    except ValueError as error:
        raise DomainError("BAD_REQUEST", str(error)) from None
    tariff = require_tariff(city.pk, category.pk)
    rules = FareRules(**tariff.rules)
    assert_coverage(city.pk, pickup, dropoff)
    try:
        route = runtime.route(Coordinate(pickup["latitude"], pickup["longitude"]),
                              Coordinate(dropoff["latitude"], dropoff["longitude"]))
    except GeoFailure as error:
        from hyzmat.geo.api import geo_error
        raise geo_error(error) from None
    try:
        fare = calculate_fare(rules, route["distance_m"], route["duration_seconds"])
    except ValueError:
        raise DomainError("TAXI_ROUTE_NOT_SUPPORTED", "Маршрут слишком короткий, длинный или выходит за пределы тарифа.", status_code=422) from None
    now = timezone.now()
    snapshot = {**fare, "tariff_id": str(tariff.pk), "tariff_version": tariff.version,
        "city_id": str(city.pk), "category_id": str(category.pk), "rules": rules.to_dict(),
        "dataset_version": route["dataset_version"], "route_computed_at": route["computed_at"]}
    quote = TaxiQuote.objects.create(client=actor, tariff=tariff, route_signature=signature,
        snapshot=snapshot, created_at=now, expires_at=now + timedelta(seconds=rules.quote_seconds))
    # Geometry is returned to the client, but is not copied into the quote database.
    return {"quote_id": quote.pk, **snapshot, "server_time": now, "expires_at": quote.expires_at,
            "route": {key: route.get(key) for key in ("geometry", "waypoints", "distance_m", "duration_seconds", "traffic_aware")},
            "modes": ["URGENT", "STANDARD"], "default_mode": "URGENT"}


def consume_quote(order, *, quote_id, detail, terms):
    if quote_id is None:
        if getattr(settings, "HYZMAT_TAXI_REQUIRE_QUOTE", False):
            raise DomainError("TAXI_QUOTE_REQUIRED", "Сначала получите стоимость поездки с сервера.", status_code=409)
        return terms, {}
    City.objects.select_for_update(no_key=True).get(pk=order.city_id)
    quote = TaxiQuote.objects.select_for_update().select_related("tariff").filter(pk=quote_id, client=order.client).first()
    if quote is None:
        raise NotFound()
    if quote.order_id is not None:
        raise DomainError("TAXI_QUOTE_USED", "Этот расчёт уже использован. Повторите исходную команду с тем же ключом.", status_code=409)
    if quote.expires_at <= timezone.now():
        raise DomainError("TAXI_QUOTE_EXPIRED", "Расчёт устарел. Обновите стоимость перед заказом.", status_code=409)
    current = require_tariff(order.city_id, order.category_id)
    if current.pk != quote.tariff_id:
        raise DomainError("TAXI_QUOTE_STALE", "Тариф изменился. Проверьте новую стоимость.", status_code=409)
    try:
        signature = route_signature(order.city_id, order.category_id, detail["pickup"], detail["dropoff"])
    except (KeyError, TypeError, ValueError):
        raise DomainError("BAD_REQUEST", "Укажите точки маршрута.") from None
    if signature != quote.route_signature:
        raise DomainError("TAXI_QUOTE_MISMATCH", "Маршрут изменился. Получите новый расчёт.", status_code=409)
    assert_coverage(order.city_id, detail["pickup"], detail["dropoff"], service_area_id=order.service_area_id)
    if not isinstance(terms, dict) or terms.keys() - {"amount_minor", "currency"}:
        raise DomainError("BAD_REQUEST", "Недопустимые поля стоимости.")
    amount = terms.get("amount_minor", quote.snapshot["recommended_amount_minor"])
    validate_price(amount, quote.snapshot)
    if terms.get("currency", "TMT") != "TMT":
        raise DomainError("BAD_REQUEST", "Валюта поездки должна быть TMT.")
    quote.order = order
    quote.save(update_fields=["order"])
    snapshot = {**quote.snapshot, "quote_id": str(quote.pk), "quote_expires_at": quote.expires_at.isoformat(),
                "initial_amount_minor": amount, "price_source": "SERVER" if amount == quote.snapshot["recommended_amount_minor"] else "CLIENT"}
    return {"amount_minor": amount, "currency": "TMT"}, snapshot


def validate_price(amount, snapshot):
    if not snapshot:
        return
    try:
        validate_offer(amount, snapshot)
    except ValueError:
        raise DomainError("TAXI_PRICE_OUT_OF_RANGE", "Цена выходит за допустимый диапазон или не соответствует шагу изменения.",
            fields={name: snapshot[name] for name in ("minimum_offer_minor", "maximum_offer_minor", "rounding_minor")}) from None


def validate_initial_publish(order):
    snapshot = order.taxi.pricing_snapshot
    if not snapshot:
        if getattr(settings, "HYZMAT_TAXI_REQUIRE_QUOTE", False):
            raise DomainError("TAXI_QUOTE_REQUIRED", "Создайте поездку с серверным расчётом.", status_code=409)
        return
    current = require_tariff(order.city_id, order.category_id)
    if current.pk != order.fare_quote.tariff_id or order.fare_quote.expires_at <= timezone.now():
        raise DomainError("TAXI_QUOTE_EXPIRED", "Перед поиском подтвердите новый расчёт: создайте новый заказ.", status_code=409)
    assert_coverage(order.city_id, order.taxi.pickup, order.taxi.dropoff, service_area_id=order.service_area_id)


def search_seconds(order):
    rules = order.taxi.pricing_snapshot.get("rules", {})
    name = "standard_search_seconds" if order.assignment_mode == "BIDDING" else "urgent_search_seconds"
    return rules.get(name, getattr(settings, "HYZMAT_ORDER_SEARCH_SECONDS", 900))


def timing_projection(order):
    from .pricing_math import mode_for_assignment
    now = timezone.now()
    round_ = order.search_rounds.filter(number=order.search_round).first()
    searching = order.status in ("SEARCHING", "NEGOTIATING")
    deadline = round_.expires_at if searching and round_ and round_.closed_at is None else None
    snapshot = order.taxi.pricing_snapshot
    return {"ride_mode": mode_for_assignment(order.assignment_mode), "server_time": now,
        "search_expires_at": deadline, "search_remaining_seconds": max(0, int((deadline - now).total_seconds())) if deadline else 0,
        "search_expired": bool(deadline and deadline <= now),
        "requires_client_confirmation": order.assignment_mode == "BIDDING",
        "recommended_amount_minor": snapshot.get("recommended_amount_minor"),
        "initial_amount_minor": snapshot.get("initial_amount_minor"), "price_source": snapshot.get("price_source"),
        "tariff_version": snapshot.get("tariff_version"), "distance_m": snapshot.get("distance_m"),
        "duration_seconds": snapshot.get("duration_seconds"), "traffic_aware": False,
        "minimum_offer_minor": snapshot.get("minimum_offer_minor"), "maximum_offer_minor": snapshot.get("maximum_offer_minor"),
        "rounding_minor": snapshot.get("rounding_minor"),
        "offer_seconds": snapshot.get("rules", {}).get("offer_seconds", settings.HYZMAT_TAXI_OFFER_SECONDS)}


def purge_unused_quotes(*, limit=1000):
    # Retain consumed quote snapshots for the order audit trail. Unused coordinates are hashes only.
    cutoff = timezone.now() - timedelta(days=1)
    ids = list(TaxiQuote.objects.filter(order__isnull=True, expires_at__lt=cutoff).order_by("expires_at").values_list("pk", flat=True)[:limit])
    return TaxiQuote.objects.filter(pk__in=ids, order__isnull=True).delete()[0]
