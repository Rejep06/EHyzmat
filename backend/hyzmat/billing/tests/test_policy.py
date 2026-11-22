import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.db import IntegrityError, close_old_connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from hyzmat.access_control.authentication import ADMIN_SESSION
from hyzmat.access_control.models import Action, Permission, Role, RoleGrant, Scope
from hyzmat.accounts.models import User
from hyzmat.audit.models import AdminAction
from hyzmat.catalog.models import (
    AssignmentMode,
    Category,
    CategoryAvailability,
    CategoryGroup,
    CategoryWorkflowConfig,
    PricingModel,
    Workflow,
)
from hyzmat.core.errors import DomainError
from hyzmat.executors.models import (
    ExecutorProfile,
    ExecutorService,
    VerificationCase,
    VerificationKind,
    VerificationState,
)
from hyzmat.executors.services import set_service_active
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.notifications.events import publish_pending
from hyzmat.notifications.models import EventTopic, OutboxEvent

from .. import entitlements, policy
from ..models import (
    BillingPolicyVersion,
    JobBoardPolicyVersion,
    MigrationGraceGrant,
    PlanCode,
    PlanVersion,
    PolicyState,
    SubscriptionPeriod,
    TransitionNotice,
    TrialGrant,
)

API = "/api/v1"
ADMIN = f"{API}/admin/billing"


class BillingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner, cls.worker, cls.other = [
            User.objects.create(phone=f"+9936500830{i}") for i in range(3)
        ]
        cls.region = Region.objects.create(
            code="billing-fixture",
            kind=RegionKind.VELAYAT,
            name_ru="Регион",
            name_tk="Region",
            is_launched=True,
            source_reference="fixture",
        )
        cls.city = City.objects.create(
            code="billing-city",
            region=cls.region,
            name_ru="Город",
            name_tk="City",
            is_launched=True,
            source_reference="fixture",
        )
        group = CategoryGroup.objects.create(
            code="billing-group", name_ru="Категории", name_tk="Category", is_published=True
        )
        cls.category = Category.objects.create(
            group=group,
            code="billing-home",
            workflow=Workflow.HOME_SERVICE,
            name_ru="Услуга",
            name_tk="Service",
            is_published=True,
        )
        cls.category.current_config = CategoryWorkflowConfig.objects.create(
            category=cls.category,
            assignment_modes=[AssignmentMode.DIRECT],
            default_assignment_mode=AssignmentMode.DIRECT,
            pricing_models=[PricingModel.FIXED],
        )
        cls.category.save(update_fields=["current_config"])
        CategoryAvailability.objects.create(
            category=cls.category, region=cls.region, is_enabled=True
        )
        scope, _ = Scope.objects.get_or_create(region_id=None, category_id=None)
        owner_grant = RoleGrant.objects.create(
            user=cls.owner, role=Role.SUPER_ADMIN, scope=scope, reason="fixture"
        )
        owner_grant.permissions.add(
            *[
                Permission.objects.get_or_create(code=action)[0]
                for action in (
                    "billing.configure",
                    "billing.grants.manage",
                    Action.FREE_MODE_ACTIVATE,
                )
            ]
        )

    def _service(self, user, *, first_activated=None, is_active=False):
        profile = ExecutorProfile.objects.create(
            user=user,
            home_city=self.city,
            display_name="Billing fixture",
            first_service_activated_at=first_activated,
        )
        profile.identity_approved_case = VerificationCase.objects.create(
            profile=profile,
            region=self.region,
            kind=VerificationKind.IDENTITY,
            state=VerificationState.APPROVED,
        )
        profile.save(update_fields=["identity_approved_case"])
        service = ExecutorService.objects.create(
            profile=profile,
            category=self.category,
            city=self.city,
            is_active=is_active,
            pricing_model=PricingModel.FIXED,
        )
        service.approved_case = VerificationCase.objects.create(
            profile=profile,
            service=service,
            category=self.category,
            region=self.region,
            kind=VerificationKind.CATEGORY,
            state=VerificationState.APPROVED,
        )
        service.save(update_fields=["approved_case"])
        return service

    def _plan(self, code=PlanCode.EXECUTOR_STANDARD):
        version = policy.create_plan_version(plan_code=code, price_minor=1000, duration_days=30)
        return policy.approve_plan_version(
            self.owner, version.pk, expected_version=version.version, effective_at=None
        )

    def _preview(self):
        draft = BillingPolicyVersion.objects.create(
            platform_subscription_sales_enabled=True,
            executor_paid_access_enforced=True,
            checkout_approval_reference="fixture-valid-checkout-approval",
        )
        return policy.preview(draft.pk, expected_version=1)

    def _admin(self, actor, *, recent_mfa=True):
        client = APIClient()
        client.force_authenticate(actor)
        if recent_mfa:
            session = client.session
            session[ADMIN_SESSION] = {"reauthenticated_at": int(time.time())}
            session.save()
        return client

    def test_trial_starts_on_actual_service_activation_and_duration_is_frozen(self):
        service = self._service(self.worker)
        self.assertFalse(TrialGrant.objects.exists())
        set_service_active(self.worker, service.pk, True)
        trial = TrialGrant.objects.get(user=self.worker)
        service.profile.refresh_from_db()
        self.assertEqual(trial.starts_at, service.profile.first_service_activated_at)
        self.assertEqual(trial.ends_at - trial.starts_at, timedelta(days=14))
        policy.update_configuration(
            expected_version=policy.configuration().version, changes={"trial_days": 21}
        )
        set_service_active(self.worker, service.pk, False)
        set_service_active(self.worker, service.pk, True)
        self.assertEqual(entitlements.start_trial(self.worker.pk, timezone.now()).pk, trial.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            TrialGrant.objects.filter(pk=trial.pk).update(ends_at=trial.ends_at + timedelta(days=7))

        other_service = self._service(self.other)
        set_service_active(self.other, other_service.pk, True)
        second = TrialGrant.objects.get(user=self.other)
        self.assertEqual(second.ends_at - second.starts_at, timedelta(days=21))
        self.assertTrue(entitlements.standard_allowed(self.worker))
        self.assertFalse(entitlements.has_pro_access(self.worker, PlanCode.EXECUTOR_PRO))
        self.assertEqual(
            OutboxEvent.objects.filter(topic=EventTopic.ENTITLEMENTS_CHANGED).count(), 2
        )

    def test_paid_renewal_stacks_and_manual_grant_is_separate(self):
        plan = self._plan()
        now = timezone.now()
        reference = uuid4()
        original = entitlements.grant_paid_period(
            self.worker.pk, plan, payment_reference=reference, now=now
        )
        self.assertEqual(original.starts_at, now)
        self.assertEqual(
            entitlements.grant_paid_period(self.worker.pk, plan, payment_reference=reference).pk,
            original.pk,
        )
        pro = self._plan(PlanCode.EXECUTOR_PRO)
        renewal = entitlements.grant_paid_period(self.worker.pk, pro, payment_reference=uuid4())
        self.assertEqual(renewal.starts_at, original.ends_at)
        self.assertFalse(entitlements.has_pro_access(self.worker, PlanCode.EXECUTOR_PRO))
        self.assertTrue(
            entitlements.has_pro_access(self.worker, PlanCode.EXECUTOR_PRO, renewal.starts_at)
        )
        grant = entitlements.issue_manual_grant(
            self.owner,
            user_id=self.worker.pk,
            plan_code=PlanCode.EXECUTOR_PRO,
            duration_days=5,
            reason="fixture compensation",
        )
        self.assertEqual(grant.entitlement.starts_at, renewal.ends_at)
        self.assertEqual(SubscriptionPeriod.objects.count(), 2)
        entitlements.revoke_paid_period(renewal.payment_reference)
        renewal.refresh_from_db()
        self.assertIsNotNone(renewal.revoked_at)
        self.assertFalse(
            entitlements.has_pro_access(self.worker, PlanCode.EXECUTOR_PRO, renewal.starts_at)
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            PlanVersion.objects.filter(pk=plan.pk).update(price_minor=1500)

    def test_commercial_readiness_reports_blockers_without_enabling_features(self):
        plan = self._plan()
        row = BillingPolicyVersion.objects.create(
            platform_subscription_sales_enabled=True,
            executor_paid_access_enforced=True,
            checkout_approval_reference="legacy-reference-not-verification",
        )
        admin = self._admin(self.owner)
        path = f"{ADMIN}/policies/{row.pk}/commercial-readiness"
        snapshot = admin.get(path)
        self.assertEqual(snapshot.status_code, 200, snapshot.content)
        self.assertEqual(snapshot.headers["ETag"], '"1"')
        self.assertIn(plan.plan_id, snapshot.data["current_approved_plan_codes"])
        self.assertEqual(snapshot.data["affected_user_kinds"], ["EXECUTOR"])
        self.assertTrue(snapshot.data["checkout_approval_reference_present"])
        self.assertFalse(snapshot.data["contract_approval_verified"])
        self.assertFalse(snapshot.data["effective_sales_enabled"])
        self.assertFalse(any(command["allowed"] for command in snapshot.data["commands"]))
        self.assertNotIn("legacy-reference-not-verification", snapshot.content.decode())
        self.assertEqual(self._admin(self.owner, recent_mfa=False).get(path).status_code, 403)
        self.assertEqual(self._admin(self.other).get(path).status_code, 403)
        jobs = admin.get(f"{ADMIN}/job-board-policy/history")
        self.assertEqual(jobs.status_code, 200, jobs.content)
        self.assertEqual(len(jobs.data["results"]), 1)
        self.assertFalse(jobs.data["results"][0]["job_paid_postings_enforced"])
        row.refresh_from_db()
        self.assertEqual(row.state, PolicyState.DRAFT)

    def test_billing_period_and_notification_history_are_scoped_and_evidence_based(self):
        permission, _ = Permission.objects.get_or_create(code=Action.BILLING_HISTORY_READ)
        owner_grant = RoleGrant.objects.get(user=self.owner)
        period_url = f"{ADMIN}/users/{self.worker.pk}/access-periods"
        notice_url = f"{ADMIN}/users/{self.worker.pk}/transition-notices"
        admin = self._admin(self.owner)
        headers = {"X-Access-Reason": "Investigate entitlement and notice delivery"}
        self.assertEqual(admin.get(period_url, headers=headers).status_code, 403)
        owner_grant.permissions.add(permission)
        plan = self._plan()
        period = entitlements.grant_paid_period(self.worker.pk, plan, payment_reference=uuid4())
        entitlements.grant_paid_period(
            self.worker.pk, plan, payment_reference=uuid4(), is_test=True
        )
        entitlements.start_trial(self.worker.pk, timezone.now())
        self.assertEqual(admin.get(period_url).status_code, 400)
        paid = admin.get(period_url, headers=headers)
        self.assertEqual(paid.status_code, 200, paid.content)
        self.assertEqual([row["id"] for row in paid.data["results"]], [str(period.pk)])
        self.assertNotIn("payment_reference", paid.data["results"][0])
        synthetic = admin.get(f"{period_url}?synthetic=true", headers=headers)
        self.assertTrue(synthetic.data["results"][0]["synthetic"])
        trial = admin.get(f"{period_url}?source=TRIAL", headers=headers)
        self.assertEqual(trial.data["results"][0]["source"], "TRIAL")
        entitlements.revoke_paid_period(period.payment_reference)
        self.assertEqual(
            admin.get(period_url, headers=headers).data["results"][0]["state"], "REVOKED"
        )

        row = BillingPolicyVersion.objects.create()
        legacy = BillingPolicyVersion.objects.create()
        TransitionNotice.objects.create(policy=legacy, user=self.worker)
        policy._notify(row, [self.worker.pk], actor_id=self.owner.pk)
        pending = admin.get(notice_url, headers=headers)
        self.assertEqual(pending.status_code, 200, pending.content)
        self.assertEqual(
            {n["state"] for n in pending.data["results"]}, {"QUEUED", "LEGACY_UNTRACKED"}
        )
        publish_pending()
        delivered = admin.get(notice_url, headers=headers)
        states = {n["policy_id"]: n for n in delivered.data["results"]}
        self.assertEqual(states[str(row.pk)]["state"], "INBOX_AVAILABLE")
        self.assertFalse(states[str(row.pk)]["external_delivery_verified"])
        self.assertEqual(states[str(legacy.pk)]["state"], "LEGACY_UNTRACKED")
        owner_grant.permissions.remove(permission)
        self.assertEqual(admin.get(notice_url, headers=headers).status_code, 403)

    @override_settings(ENVIRONMENT="development")
    def test_test_payment_period_is_excluded_in_production(self):
        pro = self._plan(PlanCode.CLIENT_PRO)
        entitlements.grant_paid_period(self.worker.pk, pro, payment_reference=uuid4(), is_test=True)
        self.assertTrue(entitlements.has_pro_access(self.worker, PlanCode.CLIENT_PRO))
        with self.settings(ENVIRONMENT="production"):
            self.assertFalse(entitlements.has_pro_access(self.worker, PlanCode.CLIENT_PRO))
            self.assertFalse(entitlements.paid_periods().exists())

    def test_paid_mode_preview_gate_grace_rollback_and_expiry(self):
        first_active = timezone.now() - timedelta(days=20)
        self._service(self.worker, first_activated=first_active, is_active=True)
        self._service(self.other, first_activated=first_active, is_active=False)
        trial = entitlements.start_trial(self.worker.pk, first_active)
        draft = self._preview()
        self.assertEqual(draft.preview_affected, 1)
        when = timezone.now() + timedelta(hours=1)
        schedule = {"expected_version": draft.version, "scheduled_for": when}
        with self.assertRaisesMessage(DomainError, "утверждённый тариф Standard"):
            policy.schedule(self.owner, draft.pk, **schedule)
        self._plan()
        with self.assertRaises(DomainError) as unavailable:
            policy.schedule(self.owner, draft.pk, **schedule)
        self.assertEqual(unavailable.exception.error_code, "PROVIDER_UNAVAILABLE")
        self.assertFalse(TransitionNotice.objects.exists())
        with patch("hyzmat.payments.providers.live_payments_available", return_value=True):
            scheduled = policy.schedule(self.owner, draft.pk, **schedule)
            self.assertEqual(scheduled.state, PolicyState.SCHEDULED)
            self.assertEqual(TransitionNotice.objects.get().user_id, self.worker.pk)
            self.assertEqual(policy.advance_scheduled(now=when), 1)
            self.assertEqual(policy.advance_scheduled(now=when), 0)
            grace = MigrationGraceGrant.objects.get()
            self.assertEqual(grace.user_id, self.worker.pk)
            self.assertEqual(grace.starts_at, when)
            self.assertEqual(grace.ends_at, when + timedelta(days=14))
            self.assertEqual(TrialGrant.objects.get().pk, trial.pk)
            self.assertTrue(entitlements.standard_allowed(self.worker, now=when))
            self.assertFalse(entitlements.standard_allowed(self.worker, now=grace.ends_at))
            self.assertFalse(entitlements.standard_allowed(self.other, now=when))
            self.assertEqual(
                set(
                    User.objects.filter(
                        entitlements.standard_access_filter("pk", now=when)
                    ).values_list("pk", flat=True)
                ),
                {self.worker.pk},
            )
            config = policy.update_configuration(
                expected_version=policy.configuration().version, changes={"sales_paused": True}
            )
            self.assertFalse(policy.purchase_available())
            self.assertTrue(policy.enforcement_enabled())
            config = policy.activate_free_mode(expected_version=config.version)
            self.assertTrue(entitlements.standard_allowed(self.worker, now=grace.ends_at))

            again = self._preview()
            later = when + timedelta(days=30)
            policy.schedule(
                self.owner, again.pk, expected_version=again.version, scheduled_for=later
            )
            self.assertEqual(policy.advance_scheduled(now=later), 1)
            self.assertEqual(MigrationGraceGrant.objects.get().pk, grace.pk)
            self.assertFalse(entitlements.standard_allowed(self.worker, now=later))
        self.assertFalse(policy.effective_flags()["platform_subscription_sales_enabled"])
        self.assertTrue(policy.effective_flags()["executor_paid_access_enforced"])
        self.assertFalse(policy.effective_flags()["job_paid_postings_enforced"])
        self.assertFalse(policy.effective_flags()["job_paid_promotions_enabled"])
        with self.assertRaises(IntegrityError), transaction.atomic():
            JobBoardPolicyVersion.objects.update(job_paid_postings_enforced=True)

    def test_catalog_flags_cannot_go_live_without_checkout(self):
        draft = BillingPolicyVersion.objects.create(
            state=PolicyState.PREVIEWED,
            client_pro_catalog_enabled=True,
            executor_pro_catalog_enabled=True,
        )
        when = timezone.now() + timedelta(hours=1)
        with self.assertRaises(DomainError) as unavailable:
            policy.schedule(
                self.owner, draft.pk, expected_version=draft.version, scheduled_for=when
            )
        self.assertEqual(unavailable.exception.error_code, "PROVIDER_UNAVAILABLE")
        config = policy.configuration()
        config.client_pro_catalog_enabled = config.executor_pro_catalog_enabled = True
        config.save(update_fields=["client_pro_catalog_enabled", "executor_pro_catalog_enabled"])
        flags = policy.effective_flags()
        self.assertFalse(flags["client_pro_catalog_enabled"])
        self.assertFalse(flags["executor_pro_catalog_enabled"])

    def test_scheduled_activation_rechecks_live_channel(self):
        self._plan()
        draft = self._preview()
        when = timezone.now() + timedelta(hours=1)
        with patch("hyzmat.payments.providers.live_payments_available", return_value=True):
            policy.schedule(
                self.owner, draft.pk, expected_version=draft.version, scheduled_for=when
            )
        self.assertEqual(policy.advance_scheduled(now=when), 1)
        draft.refresh_from_db()
        self.assertEqual(draft.state, PolicyState.BLOCKED)
        self.assertEqual(draft.failure_code, "PROVIDER_UNAVAILABLE")
        self.assertFalse(policy.enforcement_enabled())

    def test_owner_mfa_grant_replay_privacy_and_read_only_jobs_policy(self):
        owner_without_mfa = self._admin(self.owner, recent_mfa=False)
        self.assertEqual(owner_without_mfa.get(f"{ADMIN}/configuration").status_code, 403)
        admin = self._admin(self.owner)
        self.assertEqual(self._admin(self.other).get(f"{ADMIN}/configuration").status_code, 403)
        forbidden_flag = admin.post(
            f"{ADMIN}/policies",
            {"reason": "fixture", "job_paid_postings_enforced": True},
            format="json",
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(forbidden_flag.status_code, 400)
        self.assertEqual(
            admin.patch(f"{ADMIN}/job-board-policy", {}, format="json").status_code, 405
        )
        public = APIClient().get(f"{API}/plans").json()["results"]
        self.assertEqual([plan["code"] for plan in public], ["CLIENT_FREE", "EXECUTOR_STANDARD"])
        self.assertFalse(any(item["purchase_available"] for item in public))

        path = f"{ADMIN}/manual-grants"
        data = {
            "user_id": str(self.worker.pk),
            "plan_code": "EXECUTOR_STANDARD",
            "duration_days": 14,
            "reason": "fixture compensation",
        }
        headers = {"Idempotency-Key": str(uuid4())}
        response = admin.post(path, data, headers=headers, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        receipt = response.json()
        self.assertEqual(admin.post(path, data, headers=headers, format="json").status_code, 200)
        self.assertEqual(
            admin.post(
                path, {**data, "duration_days": 15}, headers=headers, format="json"
            ).status_code,
            409,
        )
        self.assertEqual(
            AdminAction.objects.filter(event__action="billing.manual_grant.issue").count(), 1
        )
        actor_client = APIClient()
        actor_client.force_authenticate(self.worker)
        grants = actor_client.get(f"{API}/subscriptions/manual-grants").json()["results"]
        self.assertEqual(grants[0]["id"], receipt["object_id"])
        self.assertNotIn("reason", grants[0])
        actor_client.force_authenticate(self.other)
        self.assertEqual(
            actor_client.get(f"{API}/subscriptions/manual-grants").json()["results"], []
        )
        publish_pending()
        self.assertEqual(actor_client.get(f"{API}/notifications").json()["results"], [])
        actor_client.force_authenticate(self.worker)
        event = actor_client.get(f"{API}/notifications").json()["results"][0]
        self.assertEqual(event["type"], EventTopic.ENTITLEMENTS_CHANGED)
        self.assertEqual(event["payload"], {})

        target = f"{path}/{receipt['object_id']}/revoke"
        headers = {"Idempotency-Key": str(uuid4()), "If-Match": response["ETag"]}
        revoke = admin.post(
            target, {"reason": "fixture revocation"}, headers=headers, format="json"
        )
        self.assertEqual(revoke.status_code, 200)
        self.assertEqual(revoke["ETag"], '"2"')
        self.assertFalse(SubscriptionPeriod.objects.exists())


class ConcurrentTrialTests(TransactionTestCase):
    def test_first_activation_grants_trial_once_across_two_transactions(self):
        user = User.objects.create(phone="+99365008750")
        gate = Barrier(2)
        now = timezone.now()

        def activate():
            close_old_connections()
            try:
                gate.wait(timeout=10)
                return entitlements.start_trial(user.pk, now).pk
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(activate) for _ in range(2)]
            self.assertEqual(len({future.result(timeout=20) for future in results}), 1)
        self.assertEqual(TrialGrant.objects.filter(user=user).count(), 1)
        self.assertEqual(
            OutboxEvent.objects.filter(topic=EventTopic.ENTITLEMENTS_CHANGED).count(), 1
        )
