from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

from django.db import connections
from django.test import TransactionTestCase

from hyzmat.access_control.authorization import require_permission
from hyzmat.access_control.models import Action, Permission, Role, RoleGrant, Scope
from hyzmat.accounts.models import User
from hyzmat.audit.models import AdminAction
from hyzmat.audit.services import record_admin_action
from hyzmat.core.errors import DomainError
from hyzmat.geo.models import City, Region, RegionKind

from ..models import ExecutorProfile, VerificationCase, VerificationKind, VerificationState
from ..services import run_case_command


class ExecutorReviewRaceTests(TransactionTestCase):
    def setUp(self):
        self.workers = [User.objects.create(phone=f"+9936180090{number}") for number in (1, 2)]
        owner = User.objects.create(phone="+99361800900")
        region = Region.objects.create(
            code="kyc-race-region", name_ru="Test", name_tk="Test", kind=RegionKind.VELAYAT
        )
        city = City.objects.create(
            region=region, code="kyc-race-city", name_ru="Test", name_tk="Test"
        )
        self.case = VerificationCase.objects.create(
            profile=ExecutorProfile.objects.create(user=owner, home_city=city, display_name="Test"),
            region=region,
            kind=VerificationKind.IDENTITY,
            state=VerificationState.SUBMITTED,
        )
        scope = Scope.objects.create(region_id=region.pk)
        permission, _ = Permission.objects.get_or_create(code=Action.EXECUTOR_IDENTITY_REVIEW)
        for user in self.workers:
            grant = RoleGrant.objects.create(user=user, scope=scope, role=Role.SUPPORT)
            grant.permissions.add(permission)

    def race(self, actors, command, payload, expected_version):
        barrier = Barrier(2)

        def attempt(entry):
            number, actor = entry

            def authorize(case):
                require_permission(actor, Action.EXECUTOR_IDENTITY_REVIEW, region_id=case.region_id)

            def audit(case):
                record_admin_action(
                    SimpleNamespace(user=actor), f"test.kyc.{command}", "verification_case", case.pk
                )

            try:
                barrier.wait(timeout=10)
                return run_case_command(
                    self.case,
                    actor,
                    command,
                    payload,
                    key=f"race-{command}-{number}",
                    expected_version=expected_version,
                    authorize=authorize,
                    audit=audit,
                )
            except DomainError as exc:
                return exc.status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(attempt, enumerate(actors)))

    def test_concurrent_start_and_decision_record_single_transition_and_audit(self):
        results = self.race(self.workers, "start", {}, 1)
        self.assertEqual(results.count(412), 1)
        self.case.refresh_from_db()
        assigned = self.case.reviewer
        self.assertEqual(self.case.state, VerificationState.UNDER_REVIEW)

        results = self.race(
            [assigned, assigned], "decide", {"decision": VerificationState.REJECTED}, 2
        )
        self.assertEqual(results.count(412), 1)
        self.case.refresh_from_db()
        self.assertEqual(self.case.state, VerificationState.REJECTED)
        self.assertEqual(
            list(self.case.history.order_by("version").values_list("command", flat=True)),
            ["start", "decide"],
        )
        self.assertEqual(AdminAction.objects.filter(event__target_id=self.case.pk).count(), 2)
