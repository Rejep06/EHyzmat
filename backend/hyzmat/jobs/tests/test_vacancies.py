from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from hyzmat.access_control.models import Action, Permission, Role, RoleGrant, Scope
from hyzmat.accounts.models import User
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.notifications.models import OutboxEvent
from hyzmat.orders.models import Order

from .. import moderation, vacancies
from ..moderation_models import ModerationAction, VacancyModerationState
from ..vacancy_models import EmployerProfile, Vacancy, VacancyStatus, VacancyView

EMPLOYERS = "/api/v1/jobs/employers"
VACANCIES = "/api/v1/jobs/vacancies"


def command(client, method, path, body=None, *, version=None, key=None):
    headers = {"Idempotency-Key": str(key or uuid4())}
    if version is not None:
        headers["If-Match"] = f'"{version}"'
    return getattr(client, method)(path, body or {}, format="json", headers=headers)


class VacancyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create(phone="+99361123601")
        cls.visitor = User.objects.create(phone="+99361123602")
        cls.moderator = User.objects.create(phone="+99361123603")
        cls.region = Region.objects.create(
            code="jobs-region",
            kind=RegionKind.VELAYAT,
            name_ru="Регион",
            name_tk="Welaýat",
            is_launched=True,
            source_reference="Test fixture",
        )
        cls.city = City.objects.create(
            region=cls.region,
            code="jobs-city",
            name_ru="Город",
            name_tk="Şäher",
            is_launched=True,
            source_reference="Test fixture",
        )
        cls.other_region = Region.objects.create(
            code="jobs-other-region",
            kind=RegionKind.VELAYAT,
            name_ru="Регион 2",
            name_tk="Welaýat",
            is_launched=True,
            source_reference="Test fixture",
        )
        cls.other_city = City.objects.create(
            region=cls.other_region,
            code="jobs-other-city",
            name_ru="Город 2",
            name_tk="Şäher",
            is_launched=True,
            source_reference="Test fixture",
        )
        scope = Scope.objects.create(region_id=cls.region.pk)
        grant = RoleGrant.objects.create(
            user=cls.moderator,
            role=Role.MODERATOR,
            scope=scope,
            reason="Job review fixture",
        )
        grant.permissions.add(
            Permission.objects.get_or_create(code=Action.JOB_VACANCIES_MODERATE)[0]
        )

    def setUp(self):
        self.owner_client = APIClient()
        self.owner_client.force_authenticate(self.owner)
        self.visitor_client = APIClient()
        self.visitor_client.force_authenticate(self.visitor)
        self.guest = APIClient()
        self.moderator_request = SimpleNamespace(user=self.moderator)
        self.employer_payload = {
            "kind": "ORGANIZATION",
            "display_name": "Тестовый работодатель",
            "region_id": str(self.region.pk),
            "city_id": str(self.city.pk),
        }
        self.vacancy_payload = {
            "title": "Инженер поддержки",
            "responsibilities": "Помощь клиентам и работа с обращениями",
            "required_skills": ["Русский язык"],
            "preferred_skills": ["SQL"],
            "workplace_mode": "HYBRID",
            "employment_type": "FULL_TIME",
            "schedule": "Понедельник–пятница",
            "conditions": "Оформление и обучение в команде",
            "salary": {
                "amount_min_minor": 500_000,
                "amount_max_minor": 800_000,
                "currency": "TMT",
                "pay_period": "MONTH",
            },
            "city_id": str(self.city.pk),
            "openings": 2,
            "expires_at": (timezone.now() + timedelta(days=14)).isoformat(),
        }

    def employer(self, *, verify=False):
        response = command(self.owner_client, "post", EMPLOYERS, self.employer_payload)
        self.assertEqual(response.status_code, 201, response.data)
        employer_id = response.data["object_id"]
        submit = command(self.owner_client, "post", f"{EMPLOYERS}/me/submit", version=1)
        self.assertEqual(submit.status_code, 200, submit.data)
        if verify:
            moderation.decide_employer(
                self.moderator_request,
                employer_id,
                decision=ModerationAction.VERIFY,
                reason="Проверены сведения работодателя",
                expected_version=2,
                key=uuid4(),
            )
        return EmployerProfile.objects.get(pk=employer_id)

    def draft(self):
        response = command(self.owner_client, "post", VACANCIES, self.vacancy_payload)
        self.assertEqual(response.status_code, 201, response.data)
        return response.data["object_id"]

    @patch("hyzmat.jobs.vacancy_views.time", return_value=1794412800)
    @patch("hyzmat.jobs.vacancy_views.VACANCY_READ_LIMIT", 1)
    def test_public_read_quota_separates_anonymous_address_and_account(self, _clock):
        self.assertEqual(self.guest.get(VACANCIES, REMOTE_ADDR="192.0.2.203").status_code, 200)
        capped = self.guest.get(VACANCIES, REMOTE_ADDR="192.0.2.203")
        self.assertEqual(capped.status_code, 429)
        self.assertEqual(capped.json()["error"]["code"], "RATE_LIMITED")
        self.assertEqual(
            self.visitor_client.get(VACANCIES, REMOTE_ADDR="192.0.2.203").status_code, 200
        )

    @patch.object(vacancies, "VACANCY_PUBLICATION_RATE", (1, "jobs-publication-test"))
    def test_publication_quota_still_allows_exact_replay(self):
        self.employer(verify=True)
        first, second = self.draft(), self.draft()
        key = uuid4()
        path = f"{VACANCIES}/{first}/submit"
        accepted = command(self.owner_client, "post", path, version=1, key=key)
        self.assertEqual(accepted.status_code, 200, accepted.data)
        capped = command(self.owner_client, "post", f"{VACANCIES}/{second}/submit", version=1)
        self.assertEqual(capped.status_code, 429, capped.data)
        replay = command(self.owner_client, "post", path, version=1, key=key)
        self.assertEqual(replay.data, {**accepted.data, "replayed": True})

    def publish(self, vacancy_id, *, version):
        submit = command(
            self.owner_client, "post", f"{VACANCIES}/{vacancy_id}/submit", version=version
        )
        self.assertEqual(submit.status_code, 200, submit.data)
        return moderation.decide_vacancy(
            self.moderator_request,
            vacancy_id,
            decision=ModerationAction.PUBLISH,
            reason="Содержание прошло проверку",
            expected_version=submit.data["version"],
            key=uuid4(),
        )

    def test_verification_and_moderation_before_publication_with_live_view_counts(self):
        employer = self.employer()
        vacancy_id = self.draft()
        public = f"{VACANCIES}/{vacancy_id}"
        owner = f"{VACANCIES}/me/{vacancy_id}"
        self.assertEqual(self.guest.get(public).status_code, 404)
        blocked = command(self.owner_client, "post", f"{public}/submit", version=1)
        self.assertEqual(blocked.status_code, 403, blocked.data)
        self.assertEqual(blocked.data["error"]["code"], "EMPLOYER_VERIFICATION_REQUIRED")
        moderation.decide_employer(
            self.moderator_request,
            employer.pk,
            decision=ModerationAction.VERIFY,
            reason="Проверены сведения работодателя",
            expected_version=2,
            key=uuid4(),
        )
        published = self.publish(vacancy_id, version=1)
        self.assertEqual(published.version, 3)
        self.assertEqual(self.visitor_client.get(owner).status_code, 404)
        listing = self.guest.get(
            VACANCIES, {"query": "инженер", "city_id": self.city.pk, "skill": "SQL"}
        )
        self.assertEqual(len(listing.data["results"]), 1)
        self.assertEqual(listing.data["results"][0]["id"], vacancy_id)
        self.assertEqual(self.guest.get(VACANCIES, {"skill": "Python"}).data["results"], [])
        self.assertEqual(self.guest.get(public).status_code, 200)
        self.assertEqual(self.owner_client.get(public).status_code, 200)
        for _ in range(2):
            card = self.visitor_client.get(public)
            self.assertEqual(card.status_code, 200)
            self.assertTrue(card.data["employer"]["verified"])
            self.assertNotIn(self.owner.phone, str(card.data))
        snapshot = self.owner_client.get(owner)
        self.assertEqual(snapshot.data["view_count"], 1)
        self.assertEqual(snapshot.data["application_count"], 0)
        self.assertEqual(VacancyView.objects.count(), 1)
        self.assertFalse(Order.objects.exists())

    def test_substantive_edits_hide_publication_and_keep_immutable_snapshots(self):
        self.employer(verify=True)
        vacancy_id = self.draft()
        self.publish(vacancy_id, version=1)
        public = f"{VACANCIES}/{vacancy_id}"
        owner = f"{VACANCIES}/me/{vacancy_id}"
        patch = command(
            self.owner_client, "patch", owner, {"title": "Ведущий инженер поддержки"}, version=3
        )
        self.assertEqual(patch.status_code, 200, patch.data)
        self.assertEqual(self.guest.get(public).status_code, 404)
        vacancy = Vacancy.objects.get(pk=vacancy_id)
        self.assertEqual((vacancy.status, vacancy.revision), (VacancyStatus.DRAFT, 2))
        history = self.owner_client.get(f"{public}/revisions")
        self.assertEqual(
            {item["snapshot"]["title"] for item in history.data["results"]},
            {"Инженер поддержки", "Ведущий инженер поддержки"},
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            vacancy.revisions.filter(revision=1).update(snapshot={})
        self.publish(vacancy_id, version=4)
        self.assertEqual(self.guest.get(public).data["title"], "Ведущий инженер поддержки")
        key = uuid4()
        paused = command(self.owner_client, "post", f"{public}/pause", version=6, key=key)
        self.assertEqual(paused.status_code, 200, paused.data)
        replay = command(self.owner_client, "post", f"{public}/pause", version=6, key=key)
        self.assertTrue(replay.data["replayed"])
        self.assertEqual(self.guest.get(public).status_code, 404)
        resumed = command(self.owner_client, "post", f"{public}/resume", version=7)
        self.assertEqual(resumed.status_code, 200, resumed.data)
        self.assertEqual(self.guest.get(public).status_code, 200)

    def test_validation_and_moderation_information_revision(self):
        self.employer(verify=True)
        invalid_payloads = (
            {"city_id": str(self.other_city.pk)},
            {"expires_at": (timezone.now() - timedelta(seconds=1)).isoformat()},
            {"salary": {**self.vacancy_payload["salary"], "amount_min_minor": 900_000}},
            {"required_skills": ["SQL", "sql"]},
            {"status": "PUBLISHED"},
        )
        for extra in invalid_payloads:
            response = command(
                self.owner_client, "post", VACANCIES, {**self.vacancy_payload, **extra}
            )
            self.assertIn(response.status_code, {400, 409}, response.data)
        self.assertFalse(Vacancy.objects.exists())
        vacancy_id = self.draft()
        public = f"{VACANCIES}/{vacancy_id}"
        owner = f"{VACANCIES}/me/{vacancy_id}"
        response = command(self.owner_client, "post", f"{public}/submit", version=1)
        self.assertEqual(response.status_code, 200, response.data)
        moderation.decide_vacancy(
            self.moderator_request,
            vacancy_id,
            decision=ModerationAction.NEEDS_INFORMATION,
            reason="Уточнить график",
            expected_version=2,
            key=uuid4(),
        )
        self.assertEqual(self.owner_client.get(owner).data["status"], VacancyStatus.PENDING_REVIEW)
        patch = command(
            self.owner_client, "patch", owner, {"schedule": "Пятидневная неделя"}, version=3
        )
        self.assertEqual(patch.status_code, 200, patch.data)
        vacancy = Vacancy.objects.get(pk=vacancy_id)
        self.assertEqual(
            vacancy.revisions.get(revision=1).moderation_case.state,
            VacancyModerationState.SUPERSEDED,
        )
        self.publish(vacancy_id, version=4)
        self.assertEqual(self.guest.get(public).data["schedule"], "Пятидневная неделя")

    def test_employer_suspension_and_expiry_take_effect_before_worker_replay(self):
        employer = self.employer(verify=True)
        vacancy_id = self.draft()
        self.publish(vacancy_id, version=1)
        public = f"{VACANCIES}/{vacancy_id}"
        moderation.decide_employer(
            self.moderator_request,
            employer.pk,
            decision=ModerationAction.SUSPEND,
            reason="Профиль проверяется повторно",
            expected_version=3,
            key=uuid4(),
        )
        self.assertEqual(self.guest.get(public).status_code, 404)
        moderation.decide_employer(
            self.moderator_request,
            employer.pk,
            decision=ModerationAction.VERIFY,
            reason="Проверка профиля завершена",
            expected_version=4,
            key=uuid4(),
        )
        self.assertEqual(self.guest.get(public).status_code, 200)
        Vacancy.objects.filter(pk=vacancy_id).update(expires_at=timezone.now())
        self.assertEqual(self.guest.get(public).status_code, 404)
        self.assertEqual(vacancies.expire_due(), 1)
        self.assertEqual(vacancies.expire_due(), 0)
        vacancy = Vacancy.objects.get(pk=vacancy_id)
        self.assertEqual(vacancy.status, VacancyStatus.EXPIRED)
        self.assertEqual(
            OutboxEvent.objects.filter(vacancy_id=vacancy_id, topic="vacancy.closed").count(), 1
        )
