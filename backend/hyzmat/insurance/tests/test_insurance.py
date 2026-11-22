from datetime import timedelta
from hashlib import sha256
from time import time
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from hyzmat.access_control.authentication import ADMIN_SESSION
from hyzmat.access_control.models import Action, Permission, Role, RoleGrant, Scope
from hyzmat.audit.models import AccessLog, AuditEvent
from hyzmat.case_evidence.models import CaseEvidence, EvidenceScan, EvidenceSource, EvidenceStatus
from hyzmat.cases.models import CasePriority, CaseReason, CaseTarget, Complaint, DisputeCase
from hyzmat.catalog.models import AssignmentMode, Category, CategoryGroup, PricingModel, Workflow
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.home_services.models import (
    AgreementAcceptance,
    AgreementKind,
    AgreementSide,
    OrderAgreement,
)
from hyzmat.notifications.events import publish_pending
from hyzmat.orders.models import Order, OrderAssignment, OrderStatus, SearchRound

from ..models import (
    ExternalPayoutReference,
    InsurancePartner,
    OrderCoverageSnapshot,
    PolicyReference,
)
from ..services import CONFIGURE, MANAGE, PAYOUT, READ, claims_allowed

API = "/api/v1"
ADMIN = f"{API}/admin/insurance"
CLAIMS = f"{API}/protection-claims"
POLICIES = f"{API}/insurance-policies"


def client(actor, *, mfa=False):
    api = APIClient()
    api.force_authenticate(actor)
    if mfa:
        session = api.session
        session[ADMIN_SESSION] = {"reauthenticated_at": int(time())}
        session.save()
    return api


def post(api, url, data, *, version=None, key=None):
    headers = {"Idempotency-Key": str(key or uuid4())}
    if version is not None:
        headers["If-Match"] = f'"{version}"'
    return api.post(url, data, format="json", headers=headers)


@override_settings(HYZMAT_INSURANCE_BACKEND="disabled")
class InsuranceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.customer, cls.executor, cls.owner, cls.reviewer, cls.outsider = (
            users.create(phone=f"+9936287250{suffix}") for suffix in range(5)
        )
        region = Region.objects.create(
            code="insurance-test", kind=RegionKind.VELAYAT, name_ru="Регион", name_tk="Welaýat"
        )
        foreign = Region.objects.create(
            code="other-insurance", kind=RegionKind.VELAYAT, name_ru="Другой", name_tk="Başga"
        )
        city = City.objects.create(
            region=region, code="insurance-city", name_ru="Город", name_tk="Şäher"
        )
        group = CategoryGroup.objects.create(
            code="insurance-services", name_ru="Услуги", name_tk="Hyzmat"
        )
        cls.category = Category.objects.create(
            code="insurance-category",
            group=group,
            name_ru="Услуга",
            name_tk="Hyzmat",
            workflow=Workflow.HOME_SERVICE,
        )
        cls.start = timezone.now().replace(microsecond=0) - timedelta(days=4)
        with patch("django.utils.timezone.now", return_value=cls.start):
            cls.order = Order.objects.create(
                client=cls.customer,
                category=cls.category,
                city=city,
                workflow=Workflow.HOME_SERVICE,
                assignment_mode=AssignmentMode.DIRECT,
                pricing_model=PricingModel.FIXED,
                status=OrderStatus.ASSIGNED,
                search_round=1,
                active_agreement_version=1,
            )
            search = SearchRound.objects.create(
                order=cls.order,
                number=1,
                assignment_mode=AssignmentMode.DIRECT,
                agreement_version=1,
                started_at=cls.start,
                expires_at=cls.start + timedelta(minutes=5),
                closed_at=cls.start,
            )
            OrderAssignment.objects.create(
                order=cls.order, search_round=search, executor=cls.executor, assigned_at=cls.start
            )
            agreement = OrderAgreement.objects.create(
                order=cls.order,
                version=1,
                kind=AgreementKind.WORK,
                amount_minor=100,
                scope="Пример",
                snapshot={},
                snapshot_hash="a" * 64,
                proposed_by=cls.customer,
            )
            for side, actor in (
                (AgreementSide.CLIENT, cls.customer),
                (AgreementSide.EXECUTOR, cls.executor),
            ):
                AgreementAcceptance.objects.create(agreement=agreement, side=side, actor=actor)
        cls.complaint = Complaint.objects.create(
            reporter=cls.customer,
            reported_user=cls.executor,
            order=cls.order,
            region=region,
            category=cls.category,
            target_type=CaseTarget.ORDER,
            reason=CaseReason.GENERAL,
            priority=CasePriority.STANDARD,
            description="Сообщение об ущербе",
            desired_resolution="Разобрать происшествие",
        )
        DisputeCase.objects.create(
            complaint=cls.complaint,
            deadline_at=timezone.now() + timedelta(days=1),
            respondent_visible_at=timezone.now(),
        )
        cls.evidence = CaseEvidence.objects.create(
            complaint=cls.complaint,
            owner=cls.customer,
            client_upload_id=uuid4(),
            source=EvidenceSource.IMAGE_UPLOAD,
            scan_result=EvidenceScan.CLEAN,
            status=EvidenceStatus.FINALIZED,
            content_type="image/png",
            size_bytes=8,
            content=b"document",
            digest=sha256(b"document").hexdigest(),
            upload_expires_at=timezone.now() + timedelta(days=1),
            finalized_at=timezone.now(),
        )
        for user, role, scope, permissions in (
            (
                cls.owner,
                Role.SUPER_ADMIN,
                Scope.objects.create(),
                (CONFIGURE, MANAGE, READ, PAYOUT),
            ),
            (
                cls.reviewer,
                Role.INSURANCE_OPERATOR,
                Scope.objects.create(region_id=region.pk),
                (MANAGE, READ, PAYOUT),
            ),
            (
                cls.outsider,
                Role.INSURANCE_OPERATOR,
                Scope.objects.create(region_id=foreign.pk),
                (MANAGE, READ, PAYOUT),
            ),
        ):
            grant = RoleGrant.objects.create(user=user, role=role, scope=scope)
            grant.permissions.add(
                *(Permission.objects.get_or_create(code=code)[0] for code in permissions)
            )

    def setUp(self):
        self.mobile = client(self.customer)
        self.executor_api = client(self.executor)
        self.admin = client(self.owner, mfa=True)
        self.reviewer_api = client(self.reviewer, mfa=True)
        self.outside = client(self.outsider, mfa=True)
        self.coverage_path = f"{API}/orders/{self.order.pk}/coverage"
        self.coverage_admin = f"{ADMIN}/orders/{self.order.pk}/coverage"

    def configure(self, code, *, synthetic=False):
        partner = post(
            self.admin,
            f"{ADMIN}/partners",
            {
                "code": code,
                "display_name": "Тестовый партнёр",
                "licence_reference": "TEST-ONLY",
                "synthetic": synthetic,
                "reason": "Модель тестовой программы",
            },
        )
        self.assertEqual(partner.status_code, 201, partner.content)
        product = post(
            self.admin,
            f"{ADMIN}/product-versions",
            {
                "partner_id": partner.data["id"],
                "category_id": str(self.category.pk),
                "code": "repair",
                "display_name": "Ущерб имуществу",
                "terms_reference": "TEST-DOC-2026",
                "risk_codes": ["damage"],
                "required_evidence": "Подтверждение факта и суммы ущерба",
                "report_within_seconds": 259200,
                "appeal_within_seconds": 259200,
                "policy_duration_seconds": 86400,
                "limit_minor": 5000,
                "valid_from": self.start.isoformat(),
                "valid_until": (timezone.now() + timedelta(days=2)).isoformat(),
                "reason": "Условия в подписанном документе",
            },
        )
        self.assertEqual(product.status_code, 201, product.content)
        return product.data["id"]

    def import_coverage(self, product_id, participant, *, code, **overrides):
        base = {
            "order_id": str(self.order.pk),
            "product_id": product_id,
            "insured_id": str(participant.pk),
            "beneficiary_id": str(participant.pk),
            "external_reference": f"policy-{code}",
            "terms_version": 1,
            "issued_at": (self.start + timedelta(days=1)).isoformat(),
            "starts_at": (self.start + timedelta(days=1)).isoformat(),
            "ends_at": (timezone.now() - timedelta(hours=1)).isoformat(),
            "risk_starts_at": (self.start + timedelta(days=2)).isoformat(),
            "evidence_id": str(self.evidence.pk),
            "reason": "Сверено с документом страховщика",
        }
        policy = post(self.admin, f"{ADMIN}/policy-confirmations", {**base, **overrides})
        self.assertEqual(policy.status_code, 201, policy.content)
        coverage = post(
            self.admin,
            self.coverage_admin,
            {
                "policy_id": policy.data["id"],
                "terms_version": 1,
                "risk_starts_at": base["risk_starts_at"],
                "risk_ends_at": base["ends_at"],
                "evidence_id": str(self.evidence.pk),
                "reason": "Привязка к согласованному заказу",
            },
            version=1,
        )
        self.assertEqual(coverage.status_code, 201, coverage.content)
        self.assertEqual(coverage.data["state"], "HISTORICAL")
        return policy.data, coverage.data

    def file_claim(self, coverage_id, *, api=None, key=None, **overrides):
        return post(
            api or self.mobile,
            CLAIMS,
            {
                "coverage_id": coverage_id,
                "complaint_id": str(self.complaint.pk),
                "risk_code": "damage",
                "occurred_at": (self.start + timedelta(days=3)).isoformat(),
                "statement": "Закрытое описание ущерба",
                **overrides,
            },
            key=key,
        )

    def refer(self, claim_id, version, code):
        result = post(
            self.admin,
            f"{ADMIN}/claims/{claim_id}/referral",
            {
                "evidence_id": str(self.evidence.pk),
                "external_reference": code,
                "referred_at": timezone.now().isoformat(),
                "reason": "Принято страховщиком",
            },
            version=version,
        )
        self.assertEqual(result.status_code, 200, result.content)
        return result

    def decide(self, claim_id, version, approved, *, api=None):
        return post(
            api or self.admin,
            f"{ADMIN}/claims/{claim_id}/decision",
            {
                "evidence_id": str(self.evidence.pk),
                "decision_reference": f"decision-{version}",
                "decided_at": timezone.now().isoformat(),
                "approved": approved,
                "reason": "Подтверждено решение страховщика",
            },
            version=version,
        )

    def payout(self, claim_id, version, code, *, key=None):
        return post(
            self.admin,
            f"{ADMIN}/claims/{claim_id}/payout",
            {
                "evidence_id": str(self.evidence.pk),
                "external_reference": code,
                "paid_at": timezone.now().isoformat(),
                "amount_minor": 1200,
                "reason": "Сверена квитанция внешней выплаты",
            },
            version=version,
            key=key,
        )

    def test_disabled_adapter_reports_unavailable_and_no_order_protection(self):
        result = self.mobile.get(self.coverage_path)
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(
            result.data, {"results": [], "next_cursor": None, "status": "NOT_CONFIRMED"}
        )
        self.assertFalse(claims_allowed(self.customer))
        self.assertEqual(self.mobile.get(f"{API}/insurance-products").status_code, 503)
        response = post(self.mobile, POLICIES, {"product_id": str(uuid4())})
        self.assertEqual(response.data["error"]["code"], "PROVIDER_UNAVAILABLE")
        self.assertFalse(PolicyReference.objects.exists())

    def test_admin_documentary_history_authorizes_before_pagination_and_preserves_partners(self):
        owner_grant = RoleGrant.objects.get(user=self.owner)
        reviewer_grant = RoleGrant.objects.get(user=self.reviewer)
        outsider_grant = RoleGrant.objects.get(user=self.outsider)
        permission, _ = Permission.objects.get_or_create(code=Action.INSURANCE_RECORDS_READ)
        old_product = self.configure("documentary-old")
        new_product = self.configure("documentary-new")
        old_policy, old_coverage = self.import_coverage(old_product, self.customer, code="old")
        new_policy, _ = self.import_coverage(new_product, self.customer, code="new")
        header = {"X-Access-Reason": "Reconcile coverage record"}

        self.assertEqual(
            self.reviewer_api.get(f"{ADMIN}/partners", headers=header).status_code, 403
        )
        for grant in (owner_grant, reviewer_grant, outsider_grant):
            grant.permissions.add(permission)
        no_mfa = client(self.reviewer).get(self.coverage_admin, headers=header)
        self.assertEqual(no_mfa.data["error"]["code"], "ADMIN_REAUTH_REQUIRED")
        self.assertEqual(self.reviewer_api.get(self.coverage_admin).status_code, 400)
        self.assertEqual(self.outside.get(self.coverage_admin, headers=header).status_code, 404)
        self.assertEqual(
            self.outside.get(f"{ADMIN}/policies/{old_policy['id']}", headers=header).status_code,
            404,
        )
        self.assertEqual(
            self.outside.get(f"{ADMIN}/product-versions", headers=header).data["results"], []
        )
        self.assertEqual(self.outside.get(f"{ADMIN}/partners", headers=header).data["results"], [])
        partners = self.reviewer_api.get(f"{ADMIN}/partners", headers=header)
        self.assertEqual(partners.status_code, 200, partners.content)
        self.assertEqual(
            {row["code"] for row in partners.data["results"]},
            {
                "documentary-old",
                "documentary-new",
            },
        )
        policy = self.reviewer_api.get(f"{ADMIN}/policies/{old_policy['id']}", headers=header)
        self.assertEqual(policy.status_code, 200, policy.content)
        self.assertEqual(policy.data["confirmation_state"], "DOCUMENTED_CONFIRMATION")
        new_record = self.reviewer_api.get(f"{ADMIN}/policies/{new_policy['id']}", headers=header)
        self.assertEqual(new_record.status_code, 200, new_record.content)
        self.assertNotEqual(policy.data["partner_id"], new_record.data["partner_id"])
        self.assertEqual(
            PolicyReference.objects.get(pk=old_policy["id"]).source_order_id, self.order.pk
        )
        localized = self.reviewer_api.post(
            f"{ADMIN}/policies/{old_policy['id']}",
            {"purpose": "COMPLIANCE_REVIEW", "reason": "Şertnamany barlamak — сверка условий"},
            format="json",
        )
        self.assertEqual(localized.status_code, 200, localized.content)
        self.assertTrue(
            AccessLog.objects.filter(reason="Şertnamany barlamak — сверка условий").exists()
        )
        for key in ("external_reference", "insured_id", "beneficiary_id", "evidence_id"):
            self.assertNotIn(key, policy.data)
        row = self.reviewer_api.get(self.coverage_admin, headers=header)
        self.assertEqual(row.status_code, 200, row.content)
        self.assertEqual(row.headers["ETag"], '"1"')
        self.assertEqual(row.data["terms_version"], 1)
        self.assertEqual(row.data["coverage_state"], "HISTORICAL")
        self.assertFalse(row.data["ready_for_new_insurance"])
        self.assertTrue(row.data["has_manage_permission"])
        self.assertTrue(any(item["id"] == old_coverage["id"] for item in row.data["results"]))
        stale = post(
            self.admin,
            self.coverage_admin,
            {
                "policy_id": old_policy["id"],
                "terms_version": 1,
                "risk_starts_at": old_coverage["risk_starts_at"],
                "risk_ends_at": old_coverage["risk_ends_at"],
                "evidence_id": str(self.evidence.pk),
                "reason": "Exercise stale order version",
            },
            version=2,
        )
        self.assertEqual(stale.status_code, 412, stale.content)
        self.assertTrue(
            AccessLog.objects.filter(event__action=Action.INSURANCE_RECORDS_READ).exists()
        )
        reviewer_grant.permissions.remove(permission)
        self.assertEqual(
            self.reviewer_api.get(self.coverage_admin, headers=header).status_code, 403
        )

    @override_settings(ENVIRONMENT="test", HYZMAT_INSURANCE_BACKEND="test")
    def test_admin_mode_separates_synthetic_and_unconfirmed_records(self):
        permission, _ = Permission.objects.get_or_create(code=Action.INSURANCE_RECORDS_READ)
        RoleGrant.objects.get(user=self.owner).permissions.add(permission)
        synthetic = self.configure("sandbox", synthetic=True)
        created = post(self.mobile, POLICIES, {"product_id": synthetic})
        self.assertEqual(created.status_code, 201, created.content)
        path = f"{ADMIN}/policies/{created.data['id']}"
        headers = {"X-Access-Reason": "Sandbox review"}
        self.assertEqual(self.admin.get(path, headers=headers).status_code, 404)
        test_record = self.admin.get(f"{path}?synthetic=true", headers=headers)
        self.assertEqual(test_record.status_code, 200, test_record.content)
        self.assertEqual(test_record.data["confirmation_state"], "SYNTHETIC_RECORD")
        with self.settings(ENVIRONMENT="production"):
            self.assertEqual(
                self.admin.get(f"{path}?synthetic=true", headers=headers).status_code, 404
            )

    @override_settings(ENVIRONMENT="test", HYZMAT_INSURANCE_BACKEND="test")
    def test_synthetic_issue_replays_and_never_displays_real_protection(self):
        product = self.configure("synthetic", synthetic=True)
        self.assertEqual(len(self.mobile.get(f"{API}/insurance-products").data["results"]), 1)
        key = uuid4()
        created = post(self.mobile, POLICIES, {"product_id": product}, key=key)
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(
            post(self.mobile, POLICIES, {"product_id": product}, key=key).data, created.data
        )
        other = post(self.executor_api, POLICIES, {"product_id": product}, key=key)
        self.assertEqual(other.status_code, 201, other.content)
        self.assertNotEqual(other.data["id"], created.data["id"])
        attachment = post(
            self.mobile, self.coverage_path, {"policy_id": created.data["id"]}, version=1
        )
        self.assertEqual(attachment.status_code, 201, attachment.content)
        self.assertEqual(attachment.data["state"], "TEST_ONLY")
        publish_pending()
        self.assertEqual(
            [event["payload"] for event in self.mobile.get(f"{API}/notifications").data["results"]],
            [{"order_id": str(self.order.pk)}],
        )
        self.assertEqual(self.executor_api.get(f"{API}/notifications").data["results"], [])
        with self.settings(ENVIRONMENT="production"):
            self.assertEqual(self.mobile.get(f"{POLICIES}/{created.data['id']}").status_code, 404)
            self.assertEqual(self.mobile.get(self.coverage_path).data["status"], "NOT_CONFIRMED")
            self.assertEqual(self.mobile.get(f"{API}/notifications").data["results"], [])

    def test_old_documented_policy_appeal_and_external_payout_with_enrollment_off(self):
        product = self.configure("old-partner")
        policy, coverage = self.import_coverage(product, self.customer, code="old")
        self.configure("new-partner")
        self.assertTrue(claims_allowed(self.customer))
        self.assertFalse(claims_allowed(self.executor))
        self.assertEqual(
            self.mobile.get(f"{POLICIES}/{policy['id']}").data["product"]["partner"]["code"],
            "old-partner",
        )
        self.assertEqual(self.executor_api.get(f"{POLICIES}/{policy['id']}").status_code, 404)
        self.assertEqual(self.file_claim(coverage["id"], risk_code="other").status_code, 409)
        self.assertEqual(
            self.file_claim(
                coverage["id"], occurred_at=(self.start + timedelta(days=1)).isoformat()
            ).status_code,
            409,
        )
        key = uuid4()
        filed = self.file_claim(coverage["id"], key=key)
        self.assertEqual(filed.status_code, 201, filed.content)
        self.assertEqual(self.file_claim(coverage["id"], key=key).data, filed.data)
        claim_id = filed.data["id"]
        self.assertEqual(self.executor_api.get(f"{CLAIMS}/{claim_id}").status_code, 404)
        staff_detail = f"{ADMIN}/claims/{claim_id}"
        headers = {"X-Access-Reason": "Рассмотрение документов"}
        self.assertEqual(self.outside.get(staff_detail, headers=headers).status_code, 404)
        self.assertEqual(self.reviewer_api.get(staff_detail).status_code, 400)
        self.assertEqual(self.reviewer_api.get(staff_detail, headers=headers).status_code, 200)
        self.assertTrue(AccessLog.objects.filter(case_id=claim_id).exists())

        self.refer(claim_id, 1, "referral")
        rejected = self.decide(claim_id, 2, False)
        self.assertEqual(rejected.status_code, 200, rejected.content)
        self.assertFalse(ExternalPayoutReference.objects.exists())
        appealed = post(
            self.mobile,
            f"{CLAIMS}/{claim_id}/appeal",
            {
                "statement": "Прошу пересмотреть заключение",
            },
            version=3,
        )
        self.assertEqual(appealed.status_code, 200, appealed.content)
        self.refer(claim_id, 4, "appeal-referral")
        self.assertEqual(self.decide(claim_id, 5, True).status_code, 403)
        approved = self.decide(claim_id, 5, True, api=self.reviewer_api)
        self.assertEqual(approved.status_code, 200, approved.content)
        self.assertFalse(ExternalPayoutReference.objects.exists())
        payout = self.payout(claim_id, 6, "external-payout")
        self.assertEqual(payout.status_code, 200, payout.content)
        self.assertEqual(payout.data["status"], "PAID")
        detail = self.mobile.get(f"{CLAIMS}/{claim_id}")
        self.assertEqual(len(detail.data["decisions"]), 2)
        self.assertEqual(detail.data["payout"]["amount_minor"], 1200)
        self.assertTrue(
            AuditEvent.objects.filter(action="insurance.payout.record", target_id=claim_id).exists()
        )

    def test_two_coverages_of_one_incident_cannot_record_two_external_payouts(self):
        product = self.configure("coordinated")
        _, first = self.import_coverage(product, self.customer, code="first")
        _, second = self.import_coverage(product, self.executor, code="second")
        for index, (coverage, api) in enumerate(
            ((first, self.mobile), (second, self.executor_api))
        ):
            filed = self.file_claim(coverage["id"], api=api)
            self.assertEqual(filed.status_code, 201, filed.content)
            claim_id = filed.data["id"]
            self.refer(claim_id, 1, f"referral-{index}")
            self.assertEqual(self.decide(claim_id, 2, True).status_code, 200)
            self.assertEqual(
                self.payout(claim_id, 3, f"payout-{index}").status_code, (200, 409)[index]
            )
        self.assertEqual(ExternalPayoutReference.objects.count(), 1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrderCoverageSnapshot.objects.filter(pk=first["id"]).update(terms_version=2)
        with self.assertRaises(IntegrityError), transaction.atomic():
            InsurancePartner.objects.update(licence_reference="silently changed")
