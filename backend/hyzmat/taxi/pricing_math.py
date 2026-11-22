"""Pure, integer-only fare rules. No network, clock, database or floating money."""
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from hashlib import sha256
import json


@dataclass(frozen=True)
class FareRules:
    base_minor: int
    per_km_minor: int
    per_minute_minor: int
    minimum_minor: int
    maximum_minor: int
    rounding_minor: int = 100
    offer_floor_bps: int = 5000
    offer_ceiling_bps: int = 30000
    quote_seconds: int = 300
    urgent_search_seconds: int = 120
    standard_search_seconds: int = 300
    invitation_seconds: int = 30
    offer_seconds: int = 60
    max_distance_m: int = 100000

    def __post_init__(self):
        for name, value in asdict(self).items():
            if type(value) is not int:
                raise ValueError(f"{name}: an integer is required")
        for name in ("base_minor", "per_km_minor", "per_minute_minor"):
            if not 0 <= getattr(self, name) <= 10**9:
                raise ValueError(f"{name}: outside 0..1000000000")
        if not 1 <= self.minimum_minor <= self.maximum_minor <= 10**12:
            raise ValueError("minimum_minor/maximum_minor: invalid bounds")
        if not 1 <= self.rounding_minor <= 10000:
            raise ValueError("rounding_minor: outside 1..10000")
        if self.minimum_minor % self.rounding_minor or self.maximum_minor % self.rounding_minor:
            raise ValueError("minimum and maximum must be multiples of rounding_minor")
        if not 1000 <= self.offer_floor_bps <= 10000 <= self.offer_ceiling_bps <= 50000:
            raise ValueError("offer bounds: invalid basis points")
        for name in ("quote_seconds", "urgent_search_seconds", "standard_search_seconds"):
            if not 30 <= getattr(self, name) <= 900:
                raise ValueError(f"{name}: outside 30..900")
        if not 10 <= self.invitation_seconds <= 120:
            raise ValueError("invitation_seconds: outside 10..120")
        if not 15 <= self.offer_seconds <= 180:
            raise ValueError("offer_seconds: outside 15..180")
        if self.invitation_seconds > min(self.urgent_search_seconds, self.standard_search_seconds):
            raise ValueError("invitation cannot outlive search")
        if self.offer_seconds > self.standard_search_seconds:
            raise ValueError("offer cannot outlive standard search")
        if not 100 <= self.max_distance_m <= 300000:
            raise ValueError("max_distance_m: outside 100..300000")

    def to_dict(self):
        return asdict(self)


def ceil_div(numerator: int, denominator: int) -> int:
    return (numerator + denominator - 1) // denominator


def metric_ceiling(value, *, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError("invalid route metric")
    try:
        number = Decimal(str(value))
        if not number.is_finite() or not 0 <= number <= maximum:
            raise ValueError("route metric out of range")
        return int(number.to_integral_value(rounding=ROUND_CEILING))
    except InvalidOperation:
        raise ValueError("invalid route metric") from None


def calculate_fare(rules: FareRules, distance_m, duration_seconds) -> dict:
    distance = metric_ceiling(distance_m, maximum=rules.max_distance_m)
    duration = metric_ceiling(duration_seconds, maximum=86400)
    if distance < 50:
        raise ValueError("pickup and destination are too close")
    distance_charge = ceil_div(distance * rules.per_km_minor, 1000)
    time_charge = ceil_div(duration * rules.per_minute_minor, 60)
    raw = rules.base_minor + distance_charge + time_charge
    amount = ceil_div(max(raw, rules.minimum_minor), rules.rounding_minor) * rules.rounding_minor
    # Never silently clamp a long/expensive trip down to the policy's maximum.
    if amount > rules.maximum_minor:
        raise ValueError("route exceeds the approved fare limit")
    lower = max(rules.minimum_minor, ceil_div(amount * rules.offer_floor_bps, 10000))
    lower = ceil_div(lower, rules.rounding_minor) * rules.rounding_minor
    upper = min(rules.maximum_minor, amount * rules.offer_ceiling_bps // 10000)
    upper = upper // rules.rounding_minor * rules.rounding_minor
    return {
        "currency": "TMT", "recommended_amount_minor": amount,
        "minimum_offer_minor": lower, "maximum_offer_minor": upper,
        "rounding_minor": rules.rounding_minor,
        "distance_m": distance, "duration_seconds": duration,
        "breakdown": {"base_minor": rules.base_minor, "distance_minor": distance_charge,
                      "time_minor": time_charge, "minimum_and_rounding_minor": amount - raw},
        "traffic_aware": False,
    }


def validate_offer(value, snapshot):
    if (type(value) is not int or not snapshot["minimum_offer_minor"] <= value <= snapshot["maximum_offer_minor"]
            or value % snapshot["rounding_minor"]):
        raise ValueError("fare is outside the allowed range or rounding step")
    return value


def route_signature(city_id, category_id, pickup, dropoff) -> str:
    """Labels/comments may change; coordinates must match within six decimals."""
    points = []
    for point in (pickup, dropoff):
        values = []
        for key, bound in (("latitude", 90), ("longitude", 180)):
            value = point.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
                raise ValueError("both coordinates are required")
            number = Decimal(str(value))
            if not number.is_finite() or not -bound <= number <= bound:
                raise ValueError("invalid coordinates")
            values.append(round(float(number), 6) or 0.0)
        points.append(values)
    data = [str(city_id), str(category_id), points]
    return sha256(json.dumps(data, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def assignment_for_mode(mode):
    try:
        return {"URGENT": "FIRST_AVAILABLE", "STANDARD": "BIDDING"}[mode]
    except (KeyError, TypeError):
        raise ValueError("ride_mode must be URGENT or STANDARD") from None


def mode_for_assignment(assignment):
    return {"FIRST_AVAILABLE": "URGENT", "BIDDING": "STANDARD"}.get(assignment)
