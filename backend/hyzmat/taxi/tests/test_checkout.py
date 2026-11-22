"""PostGIS integration suite for Stage 11. Run with the project's pinned Python/DB.

Test amounts are synthetic fixtures, NOT approved local commercial tariffs.
"""
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.gis.geos import MultiPolygon, Polygon
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.core.errors import DomainError
from hyzmat.geo.models import ServiceArea
from hyzmat.orders import commands
from hyzmat.orders.models import Order, OrderStatus
from hyzmat.taxi import offers, pricing
from hyzmat.taxi.checkout_api import book_taxi
from hyzmat.taxi.models import Offer, TaxiQuote, TaxiTariff
from hyzmat.taxi.pricing_math import FareRules
from .test_taxi import TaxiTermsTests


@override_settings(HYZMAT_TAXI_REQUIRE_QUOTE=True)
class CheckoutTests(TestCase):
    approve_driver = classmethod(TaxiTermsTests.approve_driver.__func__)
    put_available = TaxiTermsTests.put_available
    assert_domain_code = TaxiTermsTests.assert_domain_code
    make_offer = TaxiTermsTests.make_offer
    select_offer = TaxiTermsTests.select_offer

    @classmethod
    def setUpTestData(cls):
        TaxiTermsTests.setUpTestData.__func__(cls)
        polygon = Polygon(((58.3, 37.9), (58.5, 37.9), (58.5, 38.1), (58.3, 38.1), (58.3, 37.9)), srid=4326)
        ServiceArea.objects.create(city=cls.city, code="fixture", name_ru="Fixture", name_tk="Fixture",
            boundary=MultiPolygon(polygon, srid=4326), source_reference="Synthetic test fixture", is_active=True)
        cls.rules = FareRules(base_minor=1000, per_km_minor=200, per_minute_minor=50,
                              minimum_minor=1500, maximum_minor=100000).to_dict()
        cls.tariff, _ = pricing.revise_tariff(city=cls.city, category=cls.category, actor=cls.passenger,
            key=uuid4(), expected_version='"0"', enabled=True, rules=cls.rules, reason="Synthetic fixture")

    def setUp(self):
        self.detail = {"pickup": {"latitude": 37.95, "longitude": 58.38, "address": "Pickup"},
            "dropoff": {"latitude": 37.97, "longitude": 58.40, "address": "Dropoff"},
            "passenger_count": 2, "luggage_count": 1}
        self.router = patch("hyzmat.taxi.pricing.runtime.route", return_value={
            "distance_m": 2500, "duration_seconds": 360, "dataset_version": "test-only",
            "computed_at": timezone.now().isoformat(), "geometry": {"type": "LineString",
            "coordinates": [[58.38, 37.95], [58.40, 37.97]]}, "waypoints": [], "traffic_aware": False})
        self.router.start()
        self.addCleanup(self.router.stop)

    def quote(self, actor=None):
        return pricing.create_quote(actor=actor or self.passenger, city_id=self.city.pk,
            category_id=self.category.pk, pickup=self.detail["pickup"], dropoff=self.detail["dropoff"])

    def booking_data(self, quote, **changes):
        return {"city_id": self.city.pk, "category_id": self.category.pk,
            "quote_id": quote["quote_id"], "ride_mode": "URGENT", "detail": self.detail,
            "terms": {}, **changes}

    def book(self, quote=None, **changes):
        data = self.booking_data(quote or self.quote(), **changes)
        receipt = book_taxi(actor=self.passenger, key=str(uuid4()), data=data)
        return Order.objects.get(pk=receipt.order_id)

    def ready(self, mode="URGENT"):
        self.put_available(self.driver, self.service)
        self.put_available(self.other_driver, self.other_service)
        return self.book(ride_mode=mode)

    def accept(self, order, driver):
        return commands.accept_order(order.pk, actor=driver, expected_version=order.status_version,
            idempotency_key=str(uuid4()), search_round=order.search_round,
            agreement_version=order.pending_agreement_version)

    def test_quote_default_and_server_price(self):
        quote = self.quote()
        self.assertEqual(quote["recommended_amount_minor"], 1800)
        order = self.book(quote)
        self.assertEqual(order.status, OrderStatus.SEARCHING)
        self.assertEqual(order.taxi_agreements.get().amount_minor, 1800)
        self.assertEqual(order.taxi.pricing_snapshot["price_source"], "SERVER")
        self.assertEqual(order.fare_quote.pk, quote["quote_id"])
        round_ = order.search_rounds.get()
        self.assertEqual((round_.expires_at - round_.started_at).total_seconds(), 120)

    def test_customer_price_preserves_server_recommendation(self):
        order = self.book(terms={"amount_minor": 2000})
        self.assertEqual(order.taxi.pricing_snapshot["recommended_amount_minor"], 1800)
        self.assertEqual(order.taxi_agreements.get().amount_minor, 2000)
        self.assertEqual(order.taxi.pricing_snapshot["price_source"], "CLIENT")

    def test_double_submit_same_key_replays_same_order(self):
        data = self.booking_data(self.quote())
        key = str(uuid4())
        first = book_taxi(actor=self.passenger, key=key, data=data)
        second = book_taxi(actor=self.passenger, key=key, data=data)
        self.assertTrue(second.replayed)
        self.assertEqual(first.order_id, second.order_id)
        self.assertEqual(Order.objects.count(), 1)

    def test_unknown_result_key_cannot_change_amount(self):
        data = self.booking_data(self.quote())
        key = str(uuid4())
        book_taxi(actor=self.passenger, key=key, data=data)
        with self.assertRaises(DomainError):
            book_taxi(actor=self.passenger, key=key, data={**data, "terms": {"amount_minor": 2000}})
        self.assertEqual(Order.objects.count(), 1)

    def test_second_active_trip_rejected_and_quote_not_consumed(self):
        self.book()
        other = self.quote()
        self.assert_domain_code("TAXI_ACTIVE_ORDER", self.book, other)
        self.assertIsNone(TaxiQuote.objects.get(pk=other["quote_id"]).order_id)

    def test_foreign_quote_is_not_found_and_draft_rolls_back(self):
        quote = self.quote(actor=self.other_driver)
        with self.assertRaises(NotFound):
            self.book(quote)
        self.assertEqual(Order.objects.count(), 0)

    def test_expired_quote(self):
        quote = self.quote()
        with patch("hyzmat.taxi.pricing.timezone.now", return_value=quote["expires_at"]):
            self.assert_domain_code("TAXI_QUOTE_EXPIRED", self.book, quote)
        self.assertEqual(Order.objects.count(), 0)

    def test_changed_route_rejected(self):
        quote = self.quote()
        self.detail["dropoff"]["latitude"] = 37.98
        self.assert_domain_code("TAXI_QUOTE_MISMATCH", self.book, quote)

    def test_route_outside_city_rejected(self):
        self.detail["dropoff"]["longitude"] = 63.5
        self.assert_domain_code("OUTSIDE_SERVICE_AREA", self.quote)

    def test_price_outside_bounds_rejected_without_consuming_quote(self):
        quote = self.quote()
        self.assert_domain_code("TAXI_PRICE_OUT_OF_RANGE", self.book, quote, terms={"amount_minor": 100})
        self.assertIsNone(TaxiQuote.objects.get(pk=quote["quote_id"]).order_id)

    def test_tariff_revision_invalidates_unbooked_quote(self):
        quote = self.quote()
        pricing.revise_tariff(city=self.city, category=self.category, actor=self.passenger,
            key=uuid4(), expected_version='"1"', enabled=True, rules=self.rules, reason="Revised fixture")
        self.assert_domain_code("TAXI_QUOTE_STALE", self.book, quote)

    def test_disabled_tariff_blocks_new_quotes(self):
        pricing.revise_tariff(city=self.city, category=self.category, actor=self.passenger,
            key=uuid4(), expected_version='"1"', enabled=False, rules=self.rules, reason="Pause fixture")
        self.assert_domain_code("TAXI_TARIFF_UNAVAILABLE", self.quote)

    def test_tariff_revision_idempotency_and_immutable_db(self):
        key = uuid4()
        kwargs = dict(city=self.city, category=self.category, actor=self.passenger, key=key,
                      expected_version='"1"', enabled=True, rules=self.rules, reason="Revision fixture")
        first, replayed = pricing.revise_tariff(**kwargs)
        second, replayed = pricing.revise_tariff(**kwargs)
        self.assertTrue(replayed)
        self.assertEqual(first.pk, second.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            TaxiTariff.objects.filter(pk=first.pk).update(enabled=False)

    def test_urgent_assigns_one_driver_at_exact_customer_price(self):
        order = self.ready()
        self.accept(order, self.driver)
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.ASSIGNED)
        self.assertEqual(order.taxi_agreements.get(version=order.active_agreement_version).amount_minor, 1800)
        with self.assertRaises(DomainError):
            self.accept(order, self.other_driver)
        self.assertEqual(order.assignments.filter(released_at__isnull=True).count(), 1)

    def test_standard_waits_for_explicit_customer_confirmation(self):
        order = self.ready("STANDARD")
        self.make_offer(order, self.driver, amount=2000, key=str(uuid4()))
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.NEGOTIATING)
        self.assertFalse(order.assignments.exists())
        offer = offers.offers_for(order, self.passenger).get()
        self.assertEqual(offer.agreement.acceptances.count(), 1)
        self.select_offer(order, offer, agreement_version=offer.agreement_version)
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.ASSIGNED)
        self.assertEqual(offer.agreement.acceptances.count(), 2)

    def test_customer_has_own_sixty_second_confirmation_window(self):
        order = self.ready("STANDARD")
        self.make_offer(order, self.driver, amount=2000, key=str(uuid4()))
        offer = offers.offers_for(order, self.passenger).get()
        self.assertEqual((offer.expires_at - offer.created_at).total_seconds(), 60)
        self.assertEqual(offer.expires_at, offer.invitation.expires_at)

    def test_expired_offer_rejected_without_worker(self):
        order = self.ready("STANDARD")
        self.make_offer(order, self.driver, amount=2000, key=str(uuid4()))
        order.refresh_from_db()
        offer = offers.offers_for(order, self.passenger).get()
        with patch("hyzmat.taxi.offers.timezone.now", return_value=offer.expires_at):
            self.assert_domain_code("OFFER_EXPIRED", self.select_offer, order, offer,
                                    agreement_version=offer.agreement_version)
        self.assertFalse(order.assignments.exists())

    def test_offer_expiry_sweeper(self):
        order = self.ready("STANDARD")
        self.make_offer(order, self.driver, amount=2000, key=str(uuid4()))
        offer = offers.offers_for(order, self.passenger).get()
        with patch("hyzmat.taxi.offers.timezone.now", return_value=offer.expires_at + timedelta(seconds=1)):
            self.assertEqual(offers.expire_offers(), 1)
        self.assertEqual(Offer.objects.get(pk=offer.pk).status, "CLOSED")

    def test_production_disallows_old_unquoted_creation(self):
        self.assert_domain_code("TAXI_QUOTE_REQUIRED", TaxiTermsTests.draft, self)
