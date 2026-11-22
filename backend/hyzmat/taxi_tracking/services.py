import math
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.gis.db.models.functions import Distance
from django.contrib.gis.geos import Point
from django.db import transaction
from django.db.models import Exists, F, FloatField, OuterRef, Q, Subquery
from django.db.models.functions import Cast, Floor
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted, restricted_user_exists
from hyzmat.billing.entitlements import standard_access_filter
from hyzmat.catalog.models import Workflow
from hyzmat.core.errors import DomainError
from hyzmat.executors.models import AvailabilitySession, ExecutorService
from hyzmat.executors.services import _eligible_services
from hyzmat.geo.providers import Coordinate, GeoFailure
from hyzmat.geo.runtime import route as road_route
from hyzmat.orders.models import Invitation, Order, OrderAssignment, OrderStatus

from .models import TaxiPoint, TrackingStatus

FRESH_FOR = timedelta(seconds=45)
STORE_FOR = timedelta(minutes=5)
CLOCK_SKEW = timedelta(seconds=5)
UPDATE_INTERVAL = timedelta(seconds=3)
MAX_POINTS_PER_DRIVER = 50
DISTANCE_BAND_METERS = 500
LIVE_STATUSES = (
    OrderStatus.ASSIGNED,
    OrderStatus.EN_ROUTE,
    OrderStatus.ARRIVED,
    OrderStatus.IN_PROGRESS,
)


def _live_assignments():
    return OrderAssignment.objects.filter(
        order__workflow=Workflow.TAXI,
        order__status__in=LIVE_STATUSES,
        search_round__number=F("order__search_round"),
        released_at__isnull=True,
        is_executing=True,
    )


def _shared_assignments():
    return (
        _live_assignments()
        .filter(executor__status="ACTIVE")
        .filter(
            ~restricted_user_exists(
                "taxi.location.write",
                user_id=OuterRef("executor_id"),
                region_id=OuterRef("order__city__region_id"),
                category_id=OuterRef("order__category_id"),
            )
        )
    )


def _active_leases(services, now):
    return AvailabilitySession.objects.filter(
        service__in=services,
        starts_at__lte=now,
        stopped_at__isnull=True,
        expires_at__gt=now,
    ).filter(
        ~restricted_user_exists(
            "taxi.location.write",
            user_id=OuterRef("service__profile__user_id"),
            region_id=OuterRef("service__city__region_id"),
            category_id=OuterRef("service__category_id"),
        )
    )


def _qualified_driver_services(driver, now):
    return _eligible_services(
        ExecutorService.objects.filter(
            profile__user=driver,
            category__workflow=Workflow.TAXI,
            is_active=True,
            vehicle__profile_id=F("profile_id"),
            vehicle__passenger_capacity__gt=0,
            vehicle__luggage_capacity__isnull=False,
        ),
        now=now,
    ).filter(standard_access_filter("profile__user_id", now=now))


def _fresh_points(points, now):
    cutoff = now - FRESH_FOR
    return points.filter(captured_at__gte=cutoff, received_at__gte=cutoff, expires_at__gt=now)


def fresh_taxi_position_exists(now):
    scoped_points = _fresh_points(
        TaxiPoint.objects.filter(
            availability_session__service_id=OuterRef("pk"),
            availability_session__starts_at__lte=now,
            availability_session__stopped_at__isnull=True,
            availability_session__expires_at__gt=now,
            driver_id=OuterRef("profile__user_id"),
        ).filter(
            ~restricted_user_exists(
                "taxi.location.write",
                user_id=OuterRef("driver_id"),
                region_id=OuterRef("availability_session__service__city__region_id"),
                category_id=OuterRef("availability_session__service__category_id"),
            )
        ),
        now,
    )
    return Exists(scoped_points)


def fresh_taxi_services(services, order, now):
    details = order.taxi
    return services.filter(
        vehicle__profile_id=F("profile_id"),
        vehicle__passenger_capacity__gte=details.passenger_count,
        vehicle__luggage_capacity__gte=details.luggage_count,
    ).filter(fresh_taxi_position_exists(now))


def _pickup_point(order):
    pickup = order.taxi.pickup
    if pickup.get("longitude") is None or pickup.get("latitude") is None:
        return None
    return Point(pickup["longitude"], pickup["latitude"], srid=4326)


def rank_taxi_services(services, order, now, *, limit):
    points = _fresh_points(
        TaxiPoint.objects.filter(
            availability_session__in=_active_leases(services, now),
            driver_id=F("availability_session__service__profile__user_id"),
        ),
        now,
    )
    latest = points.filter(driver_id=OuterRef("driver_id")).order_by(
        "-captured_at", "-received_at", "-id"
    )
    recent_invitation = Invitation.objects.filter(
        executor_id=OuterRef("driver_id"), order__workflow=Workflow.TAXI
    ).order_by("-created_at")
    ranked = points.filter(pk=Subquery(latest.values("pk")[:1])).annotate(
        last_invited_at=Subquery(recent_invitation.values("created_at")[:1])
    )
    fairness = F("last_invited_at").asc(nulls_first=True)
    pickup = _pickup_point(order)
    if pickup is None:
        ranked = ranked.order_by(fairness, "driver_id")
    else:
        ranked = ranked.annotate(
            straight_line_m=Cast(Distance("position", pickup), FloatField())
        ).annotate(distance_band=Floor(F("straight_line_m") / DISTANCE_BAND_METERS))
        ranked = ranked.order_by("distance_band", fairness, "straight_line_m", "driver_id")
    return list(ranked.values_list("availability_session__service_id", flat=True)[:limit])


def _domain_conflict(code, message):
    return DomainError(code, message, status_code=409)


def _check_gps_scope(driver, region_id, category_id):
    if not driver.is_active or is_restricted(
        driver, "taxi.location.write", region_id=region_id, category_id=category_id
    ):
        raise DomainError("FORBIDDEN_SCOPE", "Передача позиции недоступна.", status_code=403)


def _own_live_order(driver, order_id):
    order = (
        Order.objects.select_for_update(of=("self",))
        .filter(pk=order_id, pk__in=_live_assignments().filter(executor=driver).values("order_id"))
        .select_related("city")
        .first()
    )
    if order is None:
        raise NotFound()
    return order


def _scope_for_update(driver, service_id, order, now):
    if order is not None:
        assignment = _live_assignments().filter(order=order, executor=driver).first()
        if assignment is None:
            raise NotFound()
        _check_gps_scope(driver, order.city.region_id, order.category_id)
        return {"assignment_id": assignment.pk, "availability_session_id": None}

    service = (
        _qualified_driver_services(driver, now).filter(pk=service_id).select_related("city").first()
    )
    if service is None:
        raise NotFound()
    lease = (
        AvailabilitySession.objects.select_for_update(of=("self",))
        .filter(service=service, starts_at__lte=now, stopped_at__isnull=True, expires_at__gt=now)
        .first()
    )
    if lease is None:
        raise _domain_conflict("INVALID_TRANSITION", "Включите доступность услуги такси.")
    _check_gps_scope(driver, service.city.region_id, service.category_id)
    return {"assignment_id": None, "availability_session_id": lease.pk}


def _validate_coordinate(latitude, longitude, accuracy_m):
    if (
        not all(math.isfinite(value) for value in (latitude, longitude, accuracy_m))
        or not -90 <= latitude <= 90
        or not -180 <= longitude <= 180
        or not 0 < accuracy_m <= 500
    ):
        raise DomainError("BAD_REQUEST", "Недопустимые координаты или точность.")


@transaction.atomic
def record_taxi_point(
    driver,
    *,
    client_point_id,
    latitude,
    longitude,
    accuracy_m,
    captured_at,
    consent,
    service_id=None,
    order_id=None,
    now=None,
):
    if not consent:
        raise DomainError(
            "FORBIDDEN_SCOPE", "Требуется согласие на передачу позиции.", status_code=403
        )
    if (service_id is None) == (order_id is None):
        raise DomainError("BAD_REQUEST", "Укажите услугу или заказ такси.")
    _validate_coordinate(latitude, longitude, accuracy_m)

    # Order mutations take order then executor locks. Use the same order for trip points.
    order = _own_live_order(driver, order_id) if order_id is not None else None
    driver = get_user_model().objects.select_for_update(no_key=True).get(pk=driver.pk)
    now = now or timezone.now()
    scope = _scope_for_update(driver, service_id, order, now)
    points = TaxiPoint.objects.filter(driver=driver, expires_at__gt=now)
    TaxiPoint.objects.filter(driver=driver, expires_at__lte=now).delete()

    position = Point(longitude, latitude, srid=4326)
    existing = points.filter(client_point_id=client_point_id).first()
    if existing:
        if (
            existing.position != position
            or existing.captured_at != captured_at
            or existing.accuracy_m != accuracy_m
            or any(getattr(existing, key) != value for key, value in scope.items())
        ):
            raise _domain_conflict("IDEMPOTENCY_CONFLICT", "Ключ уже связан с другой позицией.")
        return existing, False

    if timezone.is_naive(captured_at) or not now - FRESH_FOR <= captured_at <= now + CLOCK_SKEW:
        raise DomainError("BAD_REQUEST", "Время получения координат вне допустимого интервала.")
    if points.filter(**scope, captured_at__gte=captured_at).exists():
        raise _domain_conflict("INVALID_TRANSITION", "Уже получена более новая позиция.")
    if points.filter(received_at__gt=now - UPDATE_INTERVAL).exists():
        raise DomainError("RATE_LIMITED", "Слишком частые обновления позиции.", status_code=429)

    point = TaxiPoint.objects.create(
        driver=driver,
        client_point_id=client_point_id,
        position=position,
        accuracy_m=accuracy_m,
        captured_at=captured_at,
        received_at=now,
        expires_at=now + STORE_FOR,
        **scope,
    )
    retained = points.order_by("-received_at", "-id").values("pk")[:MAX_POINTS_PER_DRIVER]
    points.exclude(pk__in=Subquery(retained)).delete()
    return point, True


@transaction.atomic
def clear_driver_points(driver):
    driver = get_user_model().objects.select_for_update(no_key=True).get(pk=driver.pk)
    TaxiPoint.objects.filter(driver=driver).delete()


def purge_expired_taxi_points(*, limit=500, now=None):
    now = now or timezone.now()
    expired = TaxiPoint.objects.filter(expires_at__lte=now).order_by("expires_at", "id")
    deleted, _ = TaxiPoint.objects.filter(pk__in=Subquery(expired.values("pk")[:limit])).delete()
    return deleted


def point_payload(point, now):
    if point is None:
        return None
    return {
        "latitude": point.position.y,
        "longitude": point.position.x,
        "accuracy_m": point.accuracy_m,
        "captured_at": point.captured_at,
        "received_at": point.received_at,
        "fresh": min(point.captured_at, point.received_at) >= now - FRESH_FOR,
    }


def driver_tracking(driver, now=None):
    now = now or timezone.now()
    eligible_leases = _active_leases(_qualified_driver_services(driver, now), now)
    own_assignments = _shared_assignments().filter(executor=driver)
    point = (
        TaxiPoint.objects.filter(driver=driver, expires_at__gt=now)
        .filter(Q(availability_session__in=eligible_leases) | Q(assignment__in=own_assignments))
        .order_by("-captured_at", "-received_at", "-id")
        .first()
    )
    busy = OrderAssignment.objects.filter(executor=driver, is_executing=True).exists()
    payload = point_payload(point, now)
    connected = payload is not None and payload["fresh"]
    if busy:
        status = TrackingStatus.BUSY
    elif connected and point.availability_session_id:
        status = TrackingStatus.ONLINE
    else:
        status = TrackingStatus.OFFLINE
    return {"status": status, "connected": connected, "position": payload}


def rider_tracking(rider, order_id, now=None):
    now = now or timezone.now()
    assignments = _live_assignments().filter(order_id=order_id, order__client=rider)
    assignment = assignments.select_related("order__city", "order__taxi").first()
    if assignment is None or is_restricted(
        rider,
        "taxi.location.read",
        region_id=assignment.order.city.region_id,
        category_id=assignment.order.category_id,
    ):
        raise NotFound()
    points = TaxiPoint.objects.filter(
        assignment__in=_shared_assignments().filter(pk=assignment.pk),
        driver_id=F("assignment__executor_id"),
        expires_at__gt=now,
    ).order_by("-captured_at", "-received_at", "-id")
    pickup = _pickup_point(assignment.order)
    if pickup is not None:
        points = points.annotate(straight_line_to_pickup=Distance("position", pickup))
    point = points.first()
    payload = point_payload(point, now)
    connected = payload is not None and payload["fresh"]
    estimate = None
    if assignment.order.status in {OrderStatus.ASSIGNED, OrderStatus.EN_ROUTE}:
        if connected and pickup is not None:
            try:
                estimate = road_route(
                    Coordinate(point.position.y, point.position.x),
                    Coordinate(pickup.y, pickup.x), geometry=False,
                )
            except GeoFailure:
                # A map outage must not hide the current authorized tracking state.
                pass
    return {
        "status": TrackingStatus.BUSY,
        "connected": connected,
        "position": payload,
        "straight_line_to_pickup_m": (
            round(point.straight_line_to_pickup.m) if connected and pickup is not None else None
        ),
        "road_eta_seconds": estimate["duration_seconds"] if estimate else None,
    }
