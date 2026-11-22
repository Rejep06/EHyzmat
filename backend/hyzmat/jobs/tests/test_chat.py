from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from hyzmat.access_control.models import Restriction, RestrictionKind, Scope
from hyzmat.geo.models import Region, RegionKind
from hyzmat.jobs import applications, chat
from hyzmat.jobs.application_models import JobApplication
from hyzmat.jobs.chat_models import JobMessage
from hyzmat.jobs.resume_models import CandidateResume, CandidateResumeVersion
from hyzmat.jobs.vacancy_models import (
    EmployerKind,
    EmployerProfile,
    EmployerStatus,
    EmploymentType,
    Vacancy,
    VacancyRevision,
    VacancyStatus,
    WorkplaceMode,
)
from hyzmat.notifications.events import publish_pending
from hyzmat.notifications.inbox import read_deliveries
from hyzmat.notifications.models import OutboxEvent

CHAT_PATH = "/api/v1/jobs/conversations"


class JobChatTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.candidate = users.create(phone="+99361124001")
        cls.employer = users.create(phone="+99361124002")
        cls.outsider = users.create(phone="+99361124003")
        cls.region = Region.objects.create(
            code="job-chat-test",
            kind=RegionKind.VELAYAT,
            name_ru="Регион",
            name_tk="Test",
            is_launched=True,
            source_reference="Test fixture",
        )
        profile = EmployerProfile.objects.create(
            owner=cls.employer,
            kind=EmployerKind.ORGANIZATION,
            display_name="Тестовый работодатель",
            region=cls.region,
            status=EmployerStatus.VERIFIED,
        )
        now = timezone.now()
        cls.vacancy = Vacancy.objects.create(
            employer=profile,
            region=cls.region,
            title="Тестовая позиция",
            responsibilities="Обрабатывать заявки",
            workplace_mode=WorkplaceMode.REMOTE,
            employment_type=EmploymentType.FULL_TIME,
            schedule="Будние дни",
            conditions="Работа по графику",
            expires_at=now + timedelta(days=30),
            published_at=now,
            status=VacancyStatus.PUBLISHED,
        )
        cls.revision = VacancyRevision.objects.create(
            vacancy=cls.vacancy,
            revision=1,
            snapshot={"title": cls.vacancy.title},
            created_by=cls.employer,
        )
        cls.application = cls.create_application(cls.candidate)
        cls.conversation = chat.create_job_conversation(cls.application)

    @classmethod
    def create_application(cls, candidate):
        resume = CandidateResume.objects.create(candidate=candidate)
        version = CandidateResumeVersion.objects.create(
            resume=resume, version=1, summary="Опыт обработки заявок"
        )
        return JobApplication.objects.create(
            candidate=candidate,
            vacancy=cls.vacancy,
            vacancy_revision=cls.revision,
            resume_version=version,
        )

    def setUp(self):
        self.api = APIClient()
        self.path = f"{CHAT_PATH}/{self.conversation.pk}"

    def use(self, actor):
        self.api.force_authenticate(actor)

    def send(self, key=None, text="Добрый день", *, path=None):
        return self.api.post(
            f"{path or self.path}/messages",
            {"client_message_id": str(key or uuid4()), "text": text},
            format="json",
        )

    def test_private_thread_idempotent_send_and_monotonic_read_receipt(self):
        self.assertEqual(chat.create_job_conversation(self.application).pk, self.conversation.pk)
        self.use(self.outsider)
        self.assertEqual(self.api.get(CHAT_PATH).data["results"], [])
        self.assertEqual(self.api.get(self.path).status_code, 404)
        self.assertEqual(self.send().status_code, 404)

        self.use(self.candidate)
        key = uuid4()
        sent = self.send(key)
        self.assertEqual(sent.status_code, 201, sent.data)
        self.assertEqual(sent.data["client_message_id"], str(key))
        self.assertEqual(sent.data["kind"], "TEXT")
        self.assertFalse(sent.data["read"])
        replay = self.send(key)
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertEqual(replay.data, sent.data)
        self.assertEqual(
            self.send(key, "Другой текст").data["error"]["code"], "IDEMPOTENCY_CONFLICT"
        )
        self.assertEqual(JobMessage.objects.filter(conversation=self.conversation).count(), 1)
        self.assertEqual(OutboxEvent.objects.filter(topic="job.message.created").count(), 1)

        self.use(self.employer)
        inbound = self.api.get(f"{self.path}/messages").data["results"][0]
        self.assertEqual(inbound["sender_side"], "CANDIDATE")
        self.assertIsNone(inbound["client_message_id"])
        self.assertFalse(inbound["is_mine"])
        self.assertNotIn("sender_id", inbound)
        read = self.api.put(
            f"{self.path}/receipts", {"read_message_id": sent.data["id"]}, format="json"
        )
        self.assertEqual(read.status_code, 200, read.data)
        self.assertEqual(dict(read.data), {"delivered_sequence": 1, "read_sequence": 1})
        self.use(self.candidate)
        self.assertTrue(self.api.get(f"{self.path}/messages").data["results"][0]["read"])

    def test_withdrawal_keeps_history_and_replay_with_no_new_sends(self):
        self.use(self.candidate)
        key = uuid4()
        sent = self.send(key)
        self.assertEqual(sent.status_code, 201, sent.data)
        applications.withdraw(
            actor=self.candidate,
            application_id=self.application.pk,
            expected_version=1,
            idempotency_key=uuid4(),
        )
        self.assertFalse(self.api.get(self.path).data["can_send"])
        self.assertEqual(self.send(key).status_code, 200)
        self.use(self.employer)
        self.assertEqual(len(self.api.get(f"{self.path}/messages").data["results"]), 1)
        self.assertEqual(self.send().status_code, 409)

    def test_chat_restriction_rechecked_for_messages_and_inbox(self):
        self.use(self.candidate)
        self.assertEqual(self.send().status_code, 201)
        publish_pending()
        initial = [event for _, event in read_deliveries(self.employer, 0, limit=20)]
        self.assertEqual([event["type"] for event in initial], ["job.message.created"])
        self.assertEqual(initial[0]["payload"], {"conversation_id": str(self.conversation.pk)})

        scope = Scope.objects.create(region_id=self.region.pk)
        Restriction.objects.create(
            user=self.employer,
            kind=RestrictionKind.ACTION,
            action="chat.use",
            scope=scope,
            reason="Test restriction",
            issued_by=self.outsider,
        )
        self.assertFalse(self.api.get(self.path).data["can_send"])
        self.assertEqual(self.send().status_code, 409)
        self.use(self.employer)
        self.assertEqual(self.api.get(f"{self.path}/messages").status_code, 404)
        self.assertEqual(read_deliveries(self.employer, 0, limit=20), [])

    def test_receipt_cannot_reference_another_thread_and_limit_keeps_exact_retry(self):
        second = chat.create_job_conversation(self.create_application(self.outsider))
        self.use(self.outsider)
        foreign = self.send(path=f"{CHAT_PATH}/{second.pk}")
        self.assertEqual(foreign.status_code, 201, foreign.data)
        self.use(self.employer)
        receipt = self.api.put(
            f"{self.path}/receipts", {"read_message_id": foreign.data["id"]}, format="json"
        )
        self.assertEqual(receipt.status_code, 404)
        with patch("hyzmat.jobs.chat.MESSAGES_PER_MINUTE", 1):
            key = uuid4()
            self.assertEqual(self.send(key).status_code, 201)
            self.assertEqual(self.send(key).status_code, 200)
            self.assertEqual(self.send().status_code, 429)
