from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import TransactionTestCase
from rest_framework.test import APIClient

from hyzmat.geo.models import City, Region, RegionKind

from ..models import ExecutorProfile, VerificationDocument, VerificationState
from ..services import create_verification


class VerificationConcurrencyTests(TransactionTestCase):
    def test_same_submit_key_commits_one_transition_from_separate_connections(self):
        user_model = get_user_model()
        user = user_model.objects.create(phone="+99361123490")
        region = Region.objects.create(
            code="race-region",
            name_ru="Test",
            name_tk="Test",
            kind=RegionKind.VELAYAT,
        )
        city = City.objects.create(region=region, code="race-city", name_ru="Test", name_tk="Test")
        ExecutorProfile.objects.create(user=user, display_name="Test", home_city=city)
        case = create_verification(user, None)
        VerificationDocument.objects.create(
            case=case, content_type="image/png", size_bytes=100, digest="a" * 64
        )

        ready = Barrier(2)

        def submit():
            try:
                client = APIClient()
                client.force_authenticate(user_model.objects.get(pk=user.pk))
                ready.wait(timeout=5)
                response = client.post(
                    f"/api/v1/executor/me/verification/{case.pk}/submit",
                    {},
                    format="json",
                    HTTP_IF_MATCH='"1"',
                    HTTP_IDEMPOTENCY_KEY="raced-submit",
                )
                return response.status_code, response.json()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = [pool.submit(submit) for _ in range(2)]
            responses = [future.result(timeout=8) for future in pending]

        self.assertEqual(responses[0], responses[1])
        self.assertEqual(responses[0][0], 200)
        case.refresh_from_db()
        self.assertEqual(case.state, VerificationState.SUBMITTED)
        self.assertEqual(case.version, 2)
        self.assertEqual(case.history.filter(command="submit").count(), 1)
