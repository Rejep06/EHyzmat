"""Offline unit tests: pure pricing/coordinates; no Django or fake database."""
import math
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from hyzmat.taxi.pricing_math import (
    FareRules, assignment_for_mode, calculate_fare, metric_ceiling,
    mode_for_assignment, route_signature, validate_offer,
)


def rules(**changes):
    return FareRules(**({"base_minor": 1000, "per_km_minor": 200, "per_minute_minor": 50,
        "minimum_minor": 1500, "maximum_minor": 100000, **changes}))


class FareTests(unittest.TestCase):
    def test_default_price_example(self):
        price = calculate_fare(rules(), 2500, 360)
        self.assertEqual(price["recommended_amount_minor"], 1800)
        self.assertEqual(price["minimum_offer_minor"], 1500)
        self.assertEqual(price["maximum_offer_minor"], 5400)
        self.assertFalse(price["traffic_aware"])
        self.assertEqual(sum(price["breakdown"].values()), 1800)

    def test_minimum_and_rounding(self):
        self.assertEqual(calculate_fare(rules(), 50, 0)["recommended_amount_minor"], 1500)
        self.assertEqual(calculate_fare(rules(), 2501, 361)["recommended_amount_minor"], 1900)

    def test_fractional_metrics_round_up(self):
        price = calculate_fare(rules(), 2500.01, 360.01)
        self.assertEqual((price["distance_m"], price["duration_seconds"]), (2501, 361))

    def test_invalid_metrics(self):
        for value in (True, "100", None, -1, math.nan, math.inf, -math.inf):
            with self.subTest(value=value), self.assertRaises(ValueError):
                calculate_fare(rules(), value, 360)
            with self.subTest(duration=value), self.assertRaises(ValueError):
                calculate_fare(rules(), 2500, value)

    def test_distance_limits(self):
        for value in (0, 49, 100001):
            with self.subTest(value=value), self.assertRaises(ValueError):
                calculate_fare(rules(), value, 300)

    def test_duration_limit(self):
        with self.assertRaises(ValueError):
            calculate_fare(rules(), 2500, 86401)

    def test_never_clamp_expensive_route_to_maximum(self):
        with self.assertRaises(ValueError):
            calculate_fare(rules(maximum_minor=1500), 2500, 360)

    def test_money_and_policy_must_be_integers(self):
        for name in rules().to_dict():
            for value in (True, 1.5, "10", None):
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    rules(**{name: value})

    def test_invalid_policy_bounds(self):
        cases = [{"base_minor": -1}, {"per_km_minor": 10**9 + 1},
            {"minimum_minor": 0}, {"maximum_minor": 1000}, {"minimum_minor": 1501},
            {"maximum_minor": 100001}, {"rounding_minor": 0},
            {"offer_floor_bps": 10001}, {"offer_ceiling_bps": 9999},
            {"quote_seconds": 29}, {"urgent_search_seconds": 901},
            {"invitation_seconds": 121}, {"offer_seconds": 181},
            {"urgent_search_seconds": 30, "invitation_seconds": 60},
            {"standard_search_seconds": 30, "offer_seconds": 60}, {"max_distance_m": 300001}]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(ValueError):
                rules(**case)

    def test_driver_and_customer_same_offer_bounds(self):
        price = calculate_fare(rules(), 2500, 360)
        for value in (1500, 1800, 5400):
            self.assertEqual(validate_offer(value, price), value)
        for value in (1499, 1501, 5401, -1, 1800.0, True, None, "1800"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_offer(value, price)

    def test_randomized_invariants(self):
        generator = random.Random(11)
        for _ in range(1000):
            distance = generator.randrange(50, 99000)
            duration = generator.randrange(0, 7200)
            price = calculate_fare(rules(), distance, duration)
            amount = price["recommended_amount_minor"]
            self.assertEqual(amount % 100, 0)
            self.assertLessEqual(price["minimum_offer_minor"], amount)
            self.assertGreaterEqual(price["maximum_offer_minor"], amount)
            self.assertEqual(sum(price["breakdown"].values()), amount)
            self.assertGreaterEqual(calculate_fare(rules(), distance + 1, duration)["recommended_amount_minor"], amount)
            self.assertGreaterEqual(calculate_fare(rules(), distance, duration + 1)["recommended_amount_minor"], amount)

    def test_exact_ceiling(self):
        self.assertEqual(metric_ceiling(0.1, maximum=1), 1)
        self.assertEqual(metric_ceiling(1, maximum=1), 1)


class RouteBindingTests(unittest.TestCase):
    origin = {"latitude": 37.95, "longitude": 58.38}
    destination = {"latitude": 37.97, "longitude": 58.40}

    def signature(self, **kwargs):
        return route_signature(**{"city_id": "city", "category_id": "taxi", "pickup": self.origin,
                                  "dropoff": self.destination, **kwargs})

    def test_labels_can_change_but_route_cannot(self):
        self.assertEqual(self.signature(), self.signature(pickup={**self.origin, "address": "new label"}))
        self.assertNotEqual(self.signature(), self.signature(pickup={**self.origin, "latitude": 37.951}))

    def test_scope_bound(self):
        self.assertNotEqual(self.signature(), self.signature(city_id="another"))
        self.assertNotEqual(self.signature(), self.signature(category_id="another"))

    def test_direction_bound(self):
        self.assertNotEqual(self.signature(), self.signature(pickup=self.destination, dropoff=self.origin))

    def test_six_decimal_stability(self):
        self.assertEqual(self.signature(), self.signature(pickup={**self.origin, "latitude": 37.95000001}))

    def test_coordinates_required(self):
        for value in ({}, {"address": "text only"}, {"latitude": 38}, {"latitude": 91, "longitude": 58},
                      {"latitude": True, "longitude": 58}, {"latitude": math.nan, "longitude": 58}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.signature(pickup=value)

    def test_modes(self):
        self.assertEqual(assignment_for_mode("URGENT"), "FIRST_AVAILABLE")
        self.assertEqual(assignment_for_mode("STANDARD"), "BIDDING")
        self.assertEqual(mode_for_assignment("FIRST_AVAILABLE"), "URGENT")
        self.assertEqual(mode_for_assignment("BIDDING"), "STANDARD")
        for value in (None, "DIRECT", "urgent", {}, True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                assignment_for_mode(value)


if __name__ == "__main__":
    unittest.main()
