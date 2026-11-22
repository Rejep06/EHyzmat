import time
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from hyzmat.access_control.authentication import ADMIN_SESSION
from hyzmat.access_control.models import Action
from hyzmat.audit.models import AuditEvent
from hyzmat.catalog.models import (
    AssignmentMode,
    Category,
    CategoryAvailability,
    CategoryGroup,
    CategoryWorkflowConfig,
    PricingModel,
    Workflow,
)
from hyzmat.catalog.services import category_available
from hyzmat.catalog.tests.test_catalog import category_grant
from hyzmat.core.errors import DomainError
from hyzmat.geo.models import City, Region, RegionKind

from ..policy import require_delivery_policy, validate_parcel
from ..policy_models import DeliveryPolicy

DRAFT = {
    "allowed_content_codes": ["fixture-parcel"],
    "prohibited_content_codes": ["fixture-prohibited"],
    "max_weight_grams": 10_000,
    "max_length_cm": 100,
    "max_width_cm": 80,
    "max_height_cm": 60,
    "max_declared_value_minor": 100_000,
    "legal_reference": "Synthetic test source",
    "development_only": True,
}
PARCEL = {
    "content_code": "fixture-parcel",
    "weight_grams": 10_000,
    "length_cm": 100,
    "width_cm": 80,
    "height_cm": 60,
    "declared_value_minor": 100_000,
}


class DeliveryPolicyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.region = Region.objects.create(
            code="policy-region",
            name_ru="Область",
            name_tk="Welaýat",
            kind=RegionKind.VELAYAT,
            is_launched=True,
            source_reference="fixture",
        )
        cls.city = City.objects.create(
            code="policy-city",
            name_ru="Город",
            name_tk="Şäher",
            region=cls.region,
            is_launched=True,
            source_reference="fixture",
        )
        group = CategoryGroup.objects.create(
            code="policy-group", name_ru="Доставка", name_tk="Eltip bermek", is_published=True
        )
        cls.category = Category.objects.create(
            code="policy-delivery",
            name_ru="Доставка",
            name_tk="Eltip bermek",
            group=group,
            workflow=Workflow.DELIVERY,
        )
        cls.category.current_config = CategoryWorkflowConfig.objects.create(
            category=cls.category,
            assignment_modes=[AssignmentMode.FIRST_AVAILABLE],
            default_assignment_mode=AssignmentMode.FIRST_AVAILABLE,
            pricing_models=[PricingModel.FIXED],
        )
        cls.category.save(update_fields=["current_config"])
        CategoryAvailability.objects.create(
            category=cls.category, region=cls.region, is_enabled=True
        )
        cls.operator = get_user_model().objects.create(phone="+99365000112")
        category_grant(cls.operator, Action.CATALOG_CATEGORIES_MANAGE, category_id=cls.category.pk)

    def setUp(self):
        self.operator_client = APIClient()
        self.operator_client.force_authenticate(self.operator)
        self.public = APIClient()
        self.admin_path = f"/api/v1/admin/categories/{self.category.pk}"
        self.policy_path = f"{self.admin_path}/delivery-policies"
        self.public_path = f"/api/v1/categories/{self.category.pk}/delivery-policy"

    def fresh_mfa(self):
        session = self.operator_client.session
        session[ADMIN_SESSION] = {"reauthenticated_at": time.time()}
        session.save()

    def post(self, url, body, *, version, key=None):
        return self.operator_client.post(
            url,
            body,
            format="json",
            HTTP_IF_MATCH=f'"{version}"',
            HTTP_IDEMPOTENCY_KEY=str(key or uuid4()),
        )

    def publish(self, version):
        return self.operator_client.put(
            f"{self.admin_path}/publication",
            {"is_published": True},
            format="json",
            HTTP_IF_MATCH=f'"{version}"',
        )

    def approve(self, policy_id, version, *, key=None, reason="Проверено на тестовых данных"):
        return self.post(
            f"{self.policy_path}/{policy_id}/approve", {"reason": reason}, version=version, key=key
        )

    def test_launch_requires_explicit_approval_and_keeps_policy_metadata_private(self):
        self.assertEqual(self.publish(1).json()["error"]["code"], "WORKFLOW_UNAVAILABLE")
        no_mfa = self.post(self.policy_path, DRAFT, version=1)
        self.assertEqual(no_mfa.json()["error"]["code"], "ADMIN_REAUTH_REQUIRED")
        self.fresh_mfa()
        draft = self.post(self.policy_path, DRAFT, version=1)
        self.assertEqual(draft.status_code, 201, draft.content)
        self.assertEqual(draft["ETag"], '"2"')
        self.assertEqual(self.publish(2).status_code, 409)
        self.assertEqual(self.public.get(self.public_path).status_code, 404)
        policy_id = draft.json()["policy_id"]
        approval = self.approve(policy_id, 2)
        self.assertEqual(approval.status_code, 200, approval.content)
        self.assertEqual(approval["ETag"], '"3"')
        self.assertEqual(self.public.get(self.public_path).status_code, 404)
        self.assertEqual(self.publish(3).status_code, 200)
        self.assertTrue(category_available(self.category.pk, city_id=self.city.pk))
        result = self.public.get(
            self.public_path, {"city_id": self.city.pk}, HTTP_ACCEPT_LANGUAGE="tk"
        )
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(result.json()["allowed_content_codes"], ["fixture-parcel"])
        self.assertIn("Alyjynyň", result.json()["recipient_contact_usage"])
        self.assertNotIn("legal_reference", result.json())
        self.assertNotIn("approved_by_id", result.json())
        private = self.operator_client.get(self.policy_path).json()["results"][0]
        self.assertEqual(private["legal_reference"], DRAFT["legal_reference"])
        self.assertEqual(private["approved_by_id"], str(self.operator.pk))
        self.assertEqual(AuditEvent.objects.filter(action="delivery.policies.approve").count(), 1)

    def test_revision_replays_preserve_receipts_and_previous_limits(self):
        self.fresh_mfa()
        create_key, approval_key = uuid4(), uuid4()
        draft = self.post(self.policy_path, DRAFT, version=1, key=create_key)
        first_id = draft.json()["policy_id"]
        self.assertEqual(self.approve(first_id, 2, key=approval_key).status_code, 200)
        revised = self.post(self.policy_path, {**DRAFT, "max_weight_grams": 6000}, version=3)
        second_id = revised.json()["policy_id"]
        self.assertEqual(self.approve(second_id, 4).status_code, 200)
        first = DeliveryPolicy.objects.get(pk=first_id)
        self.assertIsNotNone(first.retired_at)
        self.assertEqual(str(require_delivery_policy(self.category.pk).pk), second_id)
        self.assertEqual(validate_parcel(self.category, PARCEL, policy=first), first)
        with self.assertRaises(DomainError) as exceeded:
            validate_parcel(self.category, PARCEL)
        self.assertIn("weight_grams", exceeded.exception.fields)
        replay_draft = self.post(self.policy_path, DRAFT, version=1, key=create_key)
        self.assertEqual(replay_draft.json(), {**draft.json(), "replayed": True})
        self.assertEqual(replay_draft["ETag"], '"2"')
        replay_approval = self.approve(first_id, 2, key=approval_key)
        self.assertTrue(replay_approval.json()["replayed"])
        self.assertEqual(replay_approval["ETag"], '"3"')
        conflict = self.approve(first_id, 2, key=approval_key, reason="Другая причина")
        self.assertEqual(conflict.json()["error"]["code"], "IDEMPOTENCY_CONFLICT")
        self.assertEqual(DeliveryPolicy.objects.count(), 2)
        self.assertEqual(AuditEvent.objects.filter(action="delivery.policies.approve").count(), 2)
        with self.assertRaises(IntegrityError), transaction.atomic():
            DeliveryPolicy.objects.filter(pk=first_id).update(max_weight_grams=200)
        with self.assertRaises(IntegrityError), transaction.atomic():
            DeliveryPolicy.objects.filter(pk=first_id).update(retired_at=None)

    def test_rejects_wrong_scope_and_invalid_policy_or_parcel(self):
        regional = get_user_model().objects.create(phone="+99365000113")
        category_grant(
            regional,
            Action.CATALOG_CATEGORIES_MANAGE,
            region_id=self.region.pk,
            category_id=self.category.pk,
        )
        regional_client = APIClient()
        regional_client.force_authenticate(regional)
        self.assertEqual(regional_client.get(self.policy_path).status_code, 404)
        self.fresh_mfa()
        conflicting = self.post(
            self.policy_path, {**DRAFT, "prohibited_content_codes": ["fixture-parcel"]}, version=1
        )
        self.assertEqual(conflicting.status_code, 400, conflicting.content)
        with self.assertRaises(IntegrityError), transaction.atomic():
            DeliveryPolicy.objects.create(
                category=self.category,
                version=1,
                created_by=self.operator,
                **{**DRAFT, "allowed_content_codes": ["fixture-parcel", "fixture-parcel"]},
            )
        draft = self.post(self.policy_path, DRAFT, version=1)
        self.assertEqual(self.approve(draft.json()["policy_id"], 2).status_code, 200)
        self.assertEqual(validate_parcel(self.category, PARCEL).version, 1)
        with self.assertRaises(DomainError) as prohibited:
            validate_parcel(self.category, {**PARCEL, "content_code": "fixture-prohibited"})
        self.assertIn("content_code", prohibited.exception.fields)
        with self.assertRaises(DomainError) as boolean:
            validate_parcel(self.category, {**PARCEL, "weight_grams": True})
        self.assertIn("weight_grams", boolean.exception.fields)

    def test_production_does_not_activate_or_publish_development_policy(self):
        self.fresh_mfa()
        draft = self.post(self.policy_path, DRAFT, version=1)
        policy_id = draft.json()["policy_id"]
        with override_settings(ENVIRONMENT="production"):
            self.assertEqual(self.approve(policy_id, 2).status_code, 409)
            self.assertEqual(self.post(self.policy_path, DRAFT, version=2).status_code, 409)
        self.assertEqual(self.approve(policy_id, 2).status_code, 200)
        self.assertEqual(self.publish(3).status_code, 200)
        self.assertEqual(self.public.get(self.public_path).status_code, 200)
        with override_settings(ENVIRONMENT="production"):
            self.assertFalse(category_available(self.category.pk, city_id=self.city.pk))
            self.assertEqual(self.public.get(self.public_path).status_code, 404)
            with self.assertRaises(DomainError):
                require_delivery_policy(self.category.pk)
            working = self.post(self.policy_path, {**DRAFT, "development_only": False}, version=4)
            self.assertEqual(working.status_code, 201, working.content)
            self.assertEqual(self.approve(working.json()["policy_id"], 5).status_code, 200)
            self.assertTrue(category_available(self.category.pk, city_id=self.city.pk))
            self.assertEqual(self.public.get(self.public_path).json()["version"], 2)
