from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from itertools import pairwise
from operator import itemgetter
from uuid import UUID
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.core.errors import DomainError
from hyzmat.orders.models import CapacityReservation, OrderAssignment

from .calendar_models import CalendarException, WeeklySchedule

SLOT_STEP_MINUTES = 15
MAX_AVAILABILITY_DAYS = 31
MAX_SLOTS = 500
MAX_WEEKLY_WINDOWS = 56
MAX_EXCEPTIONS = 366
MAX_DAILY_WINDOWS = 8
DAY = timedelta(days=1)


@dataclass(frozen=True)
class Slot:
    starts_at: datetime
    ends_at: datetime
    staff_ids: tuple[UUID, ...]


def _utc(value):
    if not isinstance(value, datetime) or timezone.is_naive(value):
        raise DomainError("BAD_REQUEST", "Передайте дату и время с часовым поясом.")
    try:
        return value.astimezone(UTC)
    except OverflowError:
        raise DomainError("BAD_REQUEST", "Дата или время выходят за допустимый диапазон.") from None


def _days(first, last):
    return (first + timedelta(days=offset) for offset in range((last - first).days + 1))


def _normalize(intervals):
    merged = []
    for lower, upper in sorted(intervals):
        if merged and lower <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(upper, merged[-1][1]))
        else:
            merged.append((lower, upper))
    return merged


@lru_cache(maxsize=2048)
def _offset_segments(day, zone):
    # Use real UTC segments so a fold maps to two possible ranges and a gap to none.
    # The padded interval covers both sides of local midnight in every IANA zone.
    midnight = datetime.combine(day, time.min, UTC)
    lower, upper = midnight - DAY, midnight + 2 * DAY
    segment_start = lower
    offset = lower.astimezone(zone).utcoffset()
    segments = []
    step = timedelta(hours=1)
    for hour in range(1, 73):
        sample = lower + step * hour
        next_offset = sample.astimezone(zone).utcoffset()
        if next_offset == offset:
            continue
        left, right = sample - step, sample
        while right - left > timedelta(microseconds=1):
            mid = left + (right - left) // 2
            if mid.astimezone(zone).utcoffset() == offset:
                left = mid
            else:
                right = mid
        segments.append((segment_start, right, offset))
        segment_start, offset = right, next_offset
    segments.append((segment_start, upper, offset))
    return segments


def _wall_windows(day, windows, zone):
    midnight = datetime.combine(day, time.min, UTC)
    for start_minute, end_minute in windows:
        local_start = midnight + timedelta(minutes=start_minute)
        local_end = midnight + timedelta(minutes=end_minute)
        for segment_start, segment_end, offset in _offset_segments(day, zone):
            lower = max(segment_start, local_start - offset)
            upper = min(segment_end, local_end - offset)
            if lower < upper:
                yield lower, upper


def _local_days(start, end, zone):
    local_start, local_end = start.astimezone(zone).date(), end.astimezone(zone).date()
    return _days(min(local_start, local_end), max(local_start, local_end))


def _working_windows(week, exceptions, zone, start, end):
    return _normalize(
        interval
        for day in _local_days(start, end, zone)
        for interval in _wall_windows(day, exceptions.get(day, week.get(day.weekday(), ())), zone)
    )


def _grid_starts(start, end, zone):
    candidates = set()
    for day in _local_days(start, end, zone):
        midnight = datetime.combine(day, time.min)
        for minute in range(0, 1440, SLOT_STEP_MINUTES):
            local = midnight + timedelta(minutes=minute)
            for fold in (0, 1):
                instant = local.replace(tzinfo=zone, fold=fold).astimezone(UTC)
                round_trip = instant.astimezone(zone).replace(tzinfo=None)
                if start <= instant < end and local == round_trip:
                    candidates.add(instant)
    return sorted(candidates)


def _covers(intervals, start, end):
    index = bisect_right(intervals, start, key=itemgetter(0))
    return index > 0 and intervals[index - 1][1] >= end


def _overlaps(intervals, start, end):
    index = bisect_left(intervals, end, key=itemgetter(0))
    return index > 0 and intervals[index - 1][1] > start


def _parse_windows(rows):
    if len(rows) > MAX_DAILY_WINDOWS:
        raise DomainError("BAD_REQUEST", "Допускается до восьми рабочих интервалов в день.")
    windows = []
    for row in rows:
        start, end = row["start_minute"], row["end_minute"]
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= 1440:
            raise DomainError("BAD_REQUEST", "Некорректный рабочий интервал.")
        windows.append((start, end))
    windows.sort()
    if any(left[1] > right[0] for left, right in pairwise(windows)):
        raise DomainError("BAD_REQUEST", "Рабочие интервалы не должны пересекаться.")
    return windows


def _schedule_rows(weekly, exceptions):
    if len(weekly) > MAX_WEEKLY_WINDOWS or len(exceptions) > MAX_EXCEPTIONS:
        raise DomainError("BAD_REQUEST", "Расписание превышает допустимый размер.")
    by_weekday = defaultdict(list)
    for row in weekly:
        weekday = row["weekday"]
        if type(weekday) is not int or not 0 <= weekday <= 6:
            raise DomainError("BAD_REQUEST", "Некорректный день недели.")
        by_weekday[weekday].append(row)
    week = {weekday: _parse_windows(rows) for weekday, rows in by_weekday.items()}
    overrides = {}
    for row in exceptions:
        day = row["date"]
        if type(day) is not date or day in overrides:
            raise DomainError("BAD_REQUEST", "Укажите одну запись исключения на каждую дату.")
        reason = row.get("reason", "")
        if not isinstance(reason, str) or len(reason) > 500:
            raise DomainError("BAD_REQUEST", "Причина исключения слишком длинная.")
        overrides[day] = (_parse_windows(row["windows"]), reason.strip())
    return week, overrides


def _exception_windows(stored):
    return [(window["start_minute"], window["end_minute"]) for window in stored]


def _calendar_conflicts(resource, week, exceptions, now):
    from .booking_models import ResourceReservation

    zone = ZoneInfo(resource.branch.timezone)
    reservations = ResourceReservation.objects.filter(
        resource=resource,
        released_at__isnull=True,
        period__overlap=DateTimeTZRange(now, None, bounds="[)"),
    ).values_list("booking_id", "period")
    return [
        str(booking_id)
        for booking_id, period in reservations
        if not _covers(
            _working_windows(week, exceptions, zone, period.lower, period.upper),
            period.lower,
            period.upper,
        )
    ]


def staff_schedule(actor, staff_id, *, lock=False):
    from .models import AppointmentStaffResource
    from .resources import require_branch_owner

    resource = AppointmentStaffResource.objects.select_related("branch").filter(pk=staff_id).first()
    if resource is None:
        raise NotFound()
    resource.branch = require_branch_owner(actor, resource.branch_id, lock=lock)
    return resource


@transaction.atomic
def replace_staff_schedule(*, actor, staff_id, expected_version, weekly, exceptions):
    resource = staff_schedule(actor, staff_id, lock=True)
    branch = resource.branch
    if branch.version != expected_version:
        raise DomainError(
            "STALE_VERSION",
            "Версия расписания изменилась.",
            status_code=412,
            fields={"version": branch.version},
        )
    week, overrides = _schedule_rows(weekly, exceptions)
    conflicts = _calendar_conflicts(
        resource, week, {day: value[0] for day, value in overrides.items()}, timezone.now()
    )
    if conflicts:
        raise DomainError(
            "CALENDAR_CONFLICT",
            "Перенесите или отмените затронутые записи перед изменением расписания.",
            status_code=409,
            fields={"booking_ids": sorted(conflicts)[:100], "booking_count": len(conflicts)},
        )
    resource.weekly_schedule.all().delete()
    resource.calendar_exceptions.all().delete()
    WeeklySchedule.objects.bulk_create(
        [
            WeeklySchedule(resource=resource, weekday=weekday, start_minute=start, end_minute=end)
            for weekday, windows in week.items()
            for start, end in windows
        ]
    )
    CalendarException.objects.bulk_create(
        [
            CalendarException(
                resource=resource,
                date=day,
                windows=[{"start_minute": start, "end_minute": end} for start, end in windows],
                reason=reason,
            )
            for day, (windows, reason) in overrides.items()
        ]
    )
    branch.version += 1
    branch.save(update_fields=["version"])
    return resource


@dataclass(frozen=True)
class _ResourceCalendar:
    resource: object
    working: list
    occupied: list
    executing: bool

    def permits(self, start, occupied_until, now):
        return (
            (not self.executing or start > now)
            and _covers(self.working, start, occupied_until)
            and not _overlaps(self.occupied, start, occupied_until)
        )


def _calendar_data(service, start, end, *, staff_id, now, exclude_booking_id, actor):
    from .booking_models import AppointmentBooking, BookingStatus, ResourceReservation
    from .resources import eligible_resources

    actor_id = getattr(actor, "pk", None)
    if actor_id is not None and actor_id == service.branch.provider.owner_id:
        return []
    prior = None
    if exclude_booking_id is not None:
        prior = (
            AppointmentBooking.objects.filter(pk=exclude_booking_id)
            .values_list("order_id", "resource_id")
            .first()
        )
    queryset = eligible_resources(
        service, now=now, retained_resource_id=prior[1] if prior else None
    )
    if staff_id is not None:
        queryset = queryset.filter(pk=staff_id)
    if actor_id is not None:
        queryset = queryset.exclude(executor_id=actor_id)
    resources = list(
        queryset.prefetch_related("weekly_schedule", "calendar_exceptions").order_by("pk")
    )
    if not resources:
        return []
    scope = DateTimeTZRange(start, end, bounds="[)")
    own_reservations = ResourceReservation.objects.filter(
        resource__in=resources, released_at__isnull=True, period__overlap=scope
    )
    person_ids = {resource.executor_id for resource in resources if resource.executor_id}
    common_reservations = CapacityReservation.objects.filter(
        executor_id__in=person_ids, released_at__isnull=True, period__overlap=scope
    )
    active_bookings = AppointmentBooking.objects.filter(
        resource__in=resources, status__in=(BookingStatus.CHECKED_IN, BookingStatus.IN_SERVICE)
    )
    active_work = OrderAssignment.objects.filter(executor_id__in=person_ids, is_executing=True)
    if exclude_booking_id is not None:
        own_reservations = own_reservations.exclude(booking_id=exclude_booking_id)
        active_bookings = active_bookings.exclude(pk=exclude_booking_id)
        if prior is not None:
            order_id, _ = prior
            common_reservations = common_reservations.exclude(assignment__order_id=order_id)
            active_work = active_work.exclude(order_id=order_id)
    executing_resources = set(active_bookings.values_list("resource_id", flat=True))
    executing_people = set(active_work.values_list("executor_id", flat=True))
    by_resource, by_person = defaultdict(list), defaultdict(list)
    for resource_id, period in own_reservations.values_list("resource_id", "period"):
        by_resource[resource_id].append((period.lower, period.upper))
    for executor_id, period in common_reservations.values_list("executor_id", "period"):
        by_person[executor_id].append((period.lower, period.upper))
    zone = ZoneInfo(service.branch.timezone)
    results = []
    for resource in resources:
        week = defaultdict(list)
        for row in resource.weekly_schedule.all():
            week[row.weekday].append((row.start_minute, row.end_minute))
        overrides = {
            row.date: _exception_windows(row.windows) for row in resource.calendar_exceptions.all()
        }
        results.append(
            _ResourceCalendar(
                resource=resource,
                working=_working_windows(week, overrides, zone, start, end),
                occupied=_normalize(by_resource[resource.pk] + by_person[resource.executor_id]),
                executing=(
                    resource.pk in executing_resources or resource.executor_id in executing_people
                ),
            )
        )
    return results


def available_slots(
    service, *, start, end, staff_id=None, now=None, exclude_booking_id=None, limit=200, actor=None
):
    start, end = _utc(start), _utc(end)
    if not timedelta(0) < end - start <= MAX_AVAILABILITY_DAYS * DAY or not 1 <= limit <= MAX_SLOTS:
        raise DomainError("BAD_REQUEST", "Укажите период до 31 дня и допустимый лимит слотов.")
    now = _utc(now or timezone.now())
    branch = service.branch
    horizon = now + timedelta(days=branch.horizon_days)
    start = max(start, now + timedelta(minutes=branch.min_lead_minutes))
    end = min(end, horizon)
    duration = timedelta(minutes=service.duration_minutes)
    buffer = timedelta(minutes=service.buffer_minutes)
    if start >= end or start + duration > end or start + duration + buffer > horizon:
        return []
    calendars = _calendar_data(
        service,
        start,
        min(end + buffer, horizon),
        staff_id=staff_id,
        now=now,
        exclude_booking_id=exclude_booking_id,
        actor=actor,
    )
    if not calendars:
        return []
    result = []
    for starts_at in _grid_starts(start, end, ZoneInfo(branch.timezone)):
        ends_at = starts_at + duration
        occupied_until = ends_at + buffer
        if ends_at > end or occupied_until > horizon:
            break
        eligible = tuple(
            entry.resource.pk
            for entry in calendars
            if entry.permits(starts_at, occupied_until, now)
        )
        if eligible:
            result.append(Slot(starts_at, ends_at, eligible))
            if len(result) == limit:
                break
    return result


def available_staff(
    service, *, starts_at, ends_at, staff_id=None, now=None, exclude_booking_id=None, actor=None
):
    starts_at, ends_at = _utc(starts_at), _utc(ends_at)
    now = _utc(now or timezone.now())
    branch = service.branch
    horizon = now + timedelta(days=branch.horizon_days)
    if (
        ends_at - starts_at != timedelta(minutes=service.duration_minutes)
        or starts_at < now + timedelta(minutes=branch.min_lead_minutes)
        or ends_at > horizon
    ):
        return []
    occupied_until = ends_at + timedelta(minutes=service.buffer_minutes)
    if occupied_until > horizon:
        return []
    local = starts_at.astimezone(ZoneInfo(branch.timezone))
    if local.minute % SLOT_STEP_MINUTES or local.second or local.microsecond:
        return []
    calendars = _calendar_data(
        service,
        starts_at,
        occupied_until,
        staff_id=staff_id,
        now=now,
        exclude_booking_id=exclude_booking_id,
        actor=actor,
    )
    return [entry.resource for entry in calendars if entry.permits(starts_at, occupied_until, now)]
