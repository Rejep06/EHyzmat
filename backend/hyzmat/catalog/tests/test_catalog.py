from io import StringIO
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from hyzmat.access_control.models import Action, Permission, Role, RoleGrant, Scope
from hyzmat.catalog.models import (
    AssignmentMode,
    Category,
    CategoryAvailability,
    CategoryGroup,
    CategoryProposal,
    CategoryWorkflowConfig,
    PricingModel,
    ProposalStatus,
    RequirementKind,
    Workflow,
)
from hyzmat.catalog.services import category_available
from hyzmat.geo.models import City, Region, RegionKind


def category_grant(user, action, *, region_id=None, category_id=None):
    scope, _ = Scope.objects.get_or_create(region_id=region_id, category_id=category_id)
    grant = RoleGrant.objects.create(user=user, scope=scope, role=Role.MODERATOR, reason="test")
    permission, _ = Permission.objects.get_or_create(code=action)
    grant.permissions.add(permission)


class CatalogTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.region = Region.objects.create(
            code="region",
            name_ru="Область",
            name_tk="Welaýat",
            kind=RegionKind.VELAYAT,
            source_reference="fixture",
            is_launched=True,
        )
        self.city = City.objects.create(
            code="city",
            name_ru="Город",
            name_tk="Şäher",
            region=self.region,
            is_launched=True,
            source_reference="fixture",
        )
        self.group = CategoryGroup.objects.create(
            code="group",
            name_ru="Услуги",
            name_tk="Hyzmatlar",
            is_published=True,
        )
        self.category = Category.objects.create(
            code="plumbing",
            name_ru="Сантехника",
            name_tk="Santehnika",
            group=self.group,
            workflow=Workflow.HOME_SERVICE,
            is_published=True,
        )
        self.category.current_config = CategoryWorkflowConfig.objects.create(
            category=self.category,
            assignment_modes=[AssignmentMode.DIRECT],
            default_assignment_mode=AssignmentMode.DIRECT,
            pricing_models=[PricingModel.DIAGNOSTIC_THEN_QUOTE],
        )
        self.category.save(update_fields=["current_config"])
        CategoryAvailability.objects.create(
            category=self.category,
            region=self.region,
            is_enabled=True,
        )

    @patch("hyzmat.catalog.services.IMPLEMENTED_WORKFLOWS", {Workflow.HOME_SERVICE})
    def test_no_unimplemented_workflow_is_visible(self):
        self.category.workflow = Workflow.APPOINTMENT
        self.category.save(update_fields=["workflow"])
        response = self.client.get("/api/v1/categories", {"city_id": self.city.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"results": [], "next_cursor": None})
        self.assertFalse(category_available(self.category.pk, city_id=self.city.pk))

    def test_city_override_closed_territory_and_locale_filter_the_public_catalog(self):
        with patch("hyzmat.catalog.services.IMPLEMENTED_WORKFLOWS", {Workflow.HOME_SERVICE}):
            params = {"city_id": str(self.city.pk), "region_id": str(self.region.pk)}
            result = self.client.get("/api/v1/categories", params, HTTP_ACCEPT_LANGUAGE="tk")
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()["results"][0]["group"]["name"], "Hyzmatlar")
            self.assertEqual(result.json()["results"][0]["assignment_modes"], ["DIRECT"])
            self.assertTrue(category_available(self.category.pk, region_id=self.region.pk))
            CategoryAvailability.objects.create(
                category=self.category,
                region=self.region,
                city=self.city,
                is_enabled=False,
            )
            self.assertFalse(category_available(self.category.pk, city_id=self.city.pk))
            self.assertFalse(category_available(self.category.pk, region_id=self.region.pk))
            CategoryAvailability.objects.filter(city=self.city).update(is_enabled=True)
            self.region.is_launched = False
            self.region.save(update_fields=["is_launched"])
            self.assertFalse(category_available(self.category.pk, city_id=self.city.pk))

    @patch("hyzmat.catalog.services.IMPLEMENTED_WORKFLOWS", {Workflow.HOME_SERVICE})
    def test_publication_refuses_a_workflow_without_implementation(self):
        admin = get_user_model().objects.create(phone="+99365000000")
        category_grant(admin, Action.CATALOG_CATEGORIES_MANAGE)
        self.client.force_authenticate(admin)
        self.category.is_published = False
        self.category.workflow = Workflow.APPOINTMENT
        self.category.save(update_fields=["is_published", "workflow"])
        response = self.client.put(
            f"/api/v1/admin/categories/{self.category.pk}/publication",
            {"is_published": True},
            format="json",
            HTTP_IF_MATCH='"1"',
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "WORKFLOW_UNAVAILABLE")
        self.category.refresh_from_db()
        self.assertFalse(self.category.is_published)

    def test_taxi_publication_requires_active_vehicle_evidence_policy(self):
        from hyzmat.catalog.models import CategoryRequirement

        self.category.workflow = Workflow.TAXI
        self.category.is_published = False
        self.category.save(update_fields=["workflow", "is_published"])
        CategoryWorkflowConfig.objects.filter(pk=self.category.current_config_id).update(
            pricing_models=[PricingModel.FIXED],
        )
        admin = get_user_model().objects.create(phone="+99365000009")
        category_grant(admin, Action.CATALOG_CATEGORIES_MANAGE)
        self.client.force_authenticate(admin)
        path = f"/api/v1/admin/categories/{self.category.pk}/publication"
        request = {"is_published": True}
        denied = self.client.put(path, request, format="json", HTTP_IF_MATCH='"1"')
        self.assertEqual(denied.status_code, 409)
        self.assertEqual(denied.json()["error"]["code"], "INVALID_TRANSITION")
        requirement = CategoryRequirement.objects.create(
            category=self.category,
            code="car-proof",
            kind=RequirementKind.VEHICLE,
            name_ru="Транспорт",
            name_tk="Ulag",
        )
        self.assertEqual(
            self.client.put(path, request, format="json", HTTP_IF_MATCH='"1"').status_code,
            200,
        )
        self.assertTrue(category_available(self.category.pk, city_id=self.city.pk))
        CategoryRequirement.objects.filter(pk=requirement.pk).update(is_active=False)
        self.assertFalse(category_available(self.category.pk, city_id=self.city.pk))

    def test_policy_revision_validates_workflow_and_persists_prior_configuration(self):
        admin = get_user_model().objects.create(phone="+99365000001")
        category_grant(admin, Action.CATALOG_CATEGORIES_MANAGE)
        self.client.force_authenticate(admin)
        path = f"/api/v1/admin/categories/{self.category.pk}/policies"
        valid = {
            "assignment_modes": [AssignmentMode.DIRECT],
            "default_assignment_mode": AssignmentMode.DIRECT,
            "pricing_models": [PricingModel.FIXED],
            "order_form_schema": {"type": "object", "properties": {"rooms": {"type": "integer"}}},
        }
        bad_ref = {
            **valid,
            "order_form_schema": {"type": "object", "$ref": "https://example.invalid"},
        }
        rejected = self.client.post(path, bad_ref, format="json", HTTP_IF_MATCH='"1"')
        self.assertEqual(rejected.status_code, 400)
        updated = self.client.post(path, valid, format="json", HTTP_IF_MATCH='"1"')
        self.assertEqual(updated.status_code, 201, updated.content)
        self.assertEqual(updated.headers["ETag"], '"2"')
        stale = self.client.post(path, valid, format="json", HTTP_IF_MATCH='"1"')
        self.assertEqual(stale.status_code, 412)
        self.assertEqual(self.category.configs.count(), 2)
        self.assertEqual(
            self.category.configs.get(version=1).pricing_models, ["DIAGNOSTIC_THEN_QUOTE"]
        )

    def test_publication_preview_enforces_effective_coverage_without_mutation(self):
        self.category.is_published = False
        self.category.save(update_fields=["is_published"])
        category_id = self.category.pk
        admin = get_user_model().objects.create(phone="+99365000011")
        category_grant(admin, Action.CATALOG_CATEGORIES_MANAGE, category_id=category_id)
        self.client.force_authenticate(admin)
        path = f"/api/v1/admin/categories/{category_id}/publication"
        ready = self.client.get(f"{path}/preview")
        self.assertEqual(ready.status_code, 200, ready.content)
        self.assertEqual(ready["ETag"], '"1"')
        self.assertEqual(ready.json(), {"publishable": True, "blockers": [], "version": 1})
        self.category.refresh_from_db()
        self.assertFalse(self.category.is_published)

        self.city.is_launched = False
        self.city.save(update_fields=["is_launched"])
        closed = self.client.get(f"{path}/preview")
        self.assertEqual(
            closed.json()["blockers"], [{"code": "NO_LAUNCHED_COVERAGE", "scope": "CATEGORY"}]
        )
        stage = self.client.put(
            path, {"is_published": True}, format="json", HTTP_IF_MATCH=ready["ETag"]
        )
        self.assertEqual(stage.status_code, 409)
        self.category.refresh_from_db()
        self.assertFalse(self.category.is_published)
        self.assertEqual(self.category.version, 1)
        self.assertEqual(self.category.configs.get(version=1).pk, self.category.current_config_id)

        operator = get_user_model().objects.create(phone="+99365000012")
        category_grant(
            operator,
            Action.CATALOG_CATEGORIES_MANAGE,
            category_id=category_id,
            region_id=self.region.pk,
        )
        self.client.force_authenticate(operator)
        self.assertEqual(self.client.get(f"{path}/preview").status_code, 404)

    def test_scoped_availability_setting_has_its_own_read_view_and_version(self):
        operator = get_user_model().objects.create(phone="+99365000008")
        category_grant(
            operator,
            Action.CATALOG_CATEGORIES_MANAGE,
            region_id=self.region.pk,
            category_id=self.category.pk,
        )
        self.client.force_authenticate(operator)
        path = f"/api/v1/admin/categories/{self.category.pk}/availability"
        scope = {"region_id": str(self.region.pk), "city_id": str(self.city.pk)}
        state = self.client.get(path, scope)
        self.assertEqual(state.status_code, 200, state.content)
        self.assertIsNone(state.json()["is_enabled"])
        self.assertEqual(state.headers["ETag"], '"1"')
        change = self.client.put(
            path,
            {**scope, "is_enabled": False},
            format="json",
            HTTP_IF_MATCH=state.headers["ETag"],
        )
        self.assertEqual(change.status_code, 200, change.content)
        self.assertFalse(change.json()["is_enabled"])
        self.assertEqual(change.headers["ETag"], '"2"')
        category = self.client.get(f"/api/v1/admin/categories/{self.category.pk}")
        self.assertEqual(category.status_code, 404)
        unknown_scope = self.client.get(path, {"region_id": str(uuid4())})
        self.assertEqual(unknown_scope.status_code, 403)

    def test_seed_is_repeatable_and_never_launches_territories_or_categories(self):
        for _ in range(2):
            call_command("seed_dev_catalog", stdout=StringIO())
        self.assertFalse(Region.objects.get(code="ashgabat").is_launched)
        self.assertEqual(Region.objects.get(code="ashgabat").kind, RegionKind.INDEPENDENT_CITY)
        self.assertEqual(City.objects.get(code="turkmenabat").region.code, "lebap")
        self.assertFalse(Category.objects.get(code="barber").is_published)
        self.assertEqual(Category.objects.get(code="barber").configs.count(), 1)

    @override_settings(ENVIRONMENT="production")
    def test_dev_seed_fails_closed_in_production(self):
        with self.assertRaises(CommandError):
            call_command("seed_dev_catalog", stdout=StringIO())


class CategoryProposalTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create(phone="+99365000002")
        self.review = get_user_model().objects.create(phone="+99365000003")
        self.other_review = get_user_model().objects.create(phone="+99365000004")
        self.region = Region.objects.create(
            code="region",
            name_ru="Область",
            name_tk="Welaýat",
            kind=RegionKind.VELAYAT,
            source_reference="fixture",
            is_launched=True,
        )
        self.group = CategoryGroup.objects.create(
            code="group",
            name_ru="Услуги",
            name_tk="Hyzmatlar",
            is_published=True,
        )
        self.payload = {
            "name": "Новая категория",
            "description": "Описание услуги",
            "group": str(self.group.pk),
            "region": str(self.region.pk),
            "proposed_workflow": "Новый сценарий",
            "wants_to_manage": True,
        }
        for person in (self.review, self.other_review):
            category_grant(person, Action.CATALOG_PROPOSALS_REVIEW, region_id=self.region.pk)

    def test_proposal_is_idempotent_scoped_and_does_not_publish_a_category(self):
        self.client.force_authenticate(self.user)
        key = str(uuid4())
        created = self.client.post(
            "/api/v1/category-proposals",
            self.payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )
        self.assertEqual(created.status_code, 201, created.content)
        repeat = self.client.post(
            "/api/v1/category-proposals",
            self.payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )
        self.assertEqual(repeat.json()["id"], created.json()["id"])
        other_payload = {**self.payload, "name": "Другая категория"}
        conflict = self.client.post(
            "/api/v1/category-proposals",
            other_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["error"]["code"], "IDEMPOTENCY_CONFLICT")
        pid = created.json()["id"]
        key = str(uuid4())
        path = f"/api/v1/category-proposals/{pid}/submit"
        submitted = self.client.post(
            path, {}, format="json", HTTP_IDEMPOTENCY_KEY=key, HTTP_IF_MATCH='"1"'
        )
        self.assertEqual(submitted.status_code, 200, submitted.content)
        repeated = self.client.post(
            path, {}, format="json", HTTP_IDEMPOTENCY_KEY=key, HTTP_IF_MATCH='"1"'
        )
        self.assertEqual(repeated.json(), submitted.json())
        self.client.force_authenticate(self.review)
        other_detail = self.client.get(f"/api/v1/category-proposals/{pid}")
        self.assertEqual(other_detail.status_code, 404)
        review_path = f"/api/v1/admin/category-proposals/{pid}/transition"
        review = self.client.post(
            review_path,
            {"to_status": ProposalStatus.IN_REVIEW, "reason": "Принято на рассмотрение"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
            HTTP_IF_MATCH='"2"',
        )
        self.assertEqual(review.status_code, 200, review.content)
        scoped_review = f"/api/v1/admin/category-proposals/{pid}/review"
        metadata = self.client.get(scoped_review, {"limit": 1})
        self.assertEqual(metadata.status_code, 200, metadata.content)
        self.assertEqual(metadata["ETag"], '"3"')
        self.assertIn(ProposalStatus.APPROVED, metadata.json()["available_actions"])
        self.assertIsNone(metadata.json()["action_blocker"])
        self.assertEqual(metadata.json()["history"][0]["to_status"], ProposalStatus.IN_REVIEW)
        self.assertNotIn("actor", metadata.json()["history"][0])
        cursor = metadata.json()["next_cursor"]
        self.assertIsNotNone(cursor)
        second_page = self.client.get(scoped_review, {"limit": 1, "cursor": cursor})
        self.assertEqual(second_page.json()["history"][0]["to_status"], ProposalStatus.SUBMITTED)
        self.client.force_authenticate(self.other_review)
        metadata = self.client.get(scoped_review)
        self.assertEqual(metadata.json()["available_actions"], [])
        self.assertEqual(metadata.json()["action_blocker"], "ASSIGNED_TO_ANOTHER")
        self.assertEqual(
            self.client.get(scoped_review, {"limit": 1, "cursor": cursor}).status_code, 400
        )
        approve = {"to_status": ProposalStatus.APPROVED, "reason": "Одобрено концептуально"}
        attempt = self.client.post(
            review_path,
            approve,
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
            HTTP_IF_MATCH='"3"',
        )
        self.assertEqual(attempt.status_code, 403)
        self.client.force_authenticate(self.review)
        done = self.client.post(
            review_path,
            approve,
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
            HTTP_IF_MATCH='"3"',
        )
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual(CategoryProposal.objects.get(pk=pid).status, ProposalStatus.APPROVED)
        self.assertEqual(Category.objects.count(), 0)
        self.assertEqual(CategoryProposal.objects.get(pk=pid).transitions.count(), 3)

    def test_unrelated_region_cannot_read_or_moderate_proposals(self):
        self.client.force_authenticate(self.user)
        response = self.client.post(
            "/api/v1/category-proposals",
            self.payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        )
        self.assertEqual(response.status_code, 201)
        pid = response.json()["id"]
        submitted = self.client.post(
            f"/api/v1/category-proposals/{pid}/submit",
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
            HTTP_IF_MATCH='"1"',
        )
        self.assertEqual(submitted.status_code, 200)
        other_region = Region.objects.create(
            code="other",
            name_ru="Другая область",
            name_tk="Başga",
            kind=RegionKind.VELAYAT,
        )
        unauthorized = get_user_model().objects.create(phone="+99365000007")
        category_grant(unauthorized, Action.CATALOG_PROPOSALS_REVIEW, region_id=other_region.pk)
        self.client.force_authenticate(unauthorized)
        page = self.client.get("/api/v1/admin/category-proposals")
        self.assertEqual(page.json()["results"], [])
        detail = self.client.get(f"/api/v1/admin/category-proposals/{pid}")
        self.assertEqual(detail.status_code, 404)
        details = self.client.get(f"/api/v1/admin/category-proposals/{pid}/review")
        self.assertEqual(details.status_code, 404)
