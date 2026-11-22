from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from hyzmat.access_control.models import Restriction, RestrictionKind
from hyzmat.geo.models import Region, RegionKind
from hyzmat.jobs.application_models import JobApplication
from hyzmat.jobs.chat import create_job_conversation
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
from hyzmat.notifications.events import enqueue_event, publish_pending
from hyzmat.notifications.inbox import read_deliveries
from hyzmat.notifications.models import EventTopic, OutboxEvent
from hyzmat.orders.models import Order


class JobInboxTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.employer = users.create(phone="+99361122001")
        cls.candidate = users.create(phone="+99361122002")
        cls.outsider = users.create(phone="+99361122003")
        region = Region.objects.create(
            kind=RegionKind.VELAYAT, code="jobs-inbox", name_ru="Регион", name_tk="Region"
        )
        employer = EmployerProfile.objects.create(
            owner=cls.employer,
            kind=EmployerKind.ORGANIZATION,
            display_name="Тестовая организация",
            region=region,
            status=EmployerStatus.VERIFIED,
        )
        now = timezone.now()
        cls.vacancy = Vacancy.objects.create(
            employer=employer,
            region=region,
            title="Тестовая вакансия",
            responsibilities="Подготовка внутренних отчётов",
            workplace_mode=WorkplaceMode.REMOTE,
            employment_type=EmploymentType.FULL_TIME,
            schedule="Пн–пт",
            conditions="Прямой договор",
            status=VacancyStatus.PUBLISHED,
            expires_at=now + timedelta(days=5),
            published_at=now,
        )
        vacancy_revision = VacancyRevision.objects.create(
            vacancy=cls.vacancy, revision=1, snapshot={}, created_by=cls.employer
        )
        resume = CandidateResume.objects.create(candidate=cls.candidate)
        resume_version = CandidateResumeVersion.objects.create(
            resume=resume, version=1, summary="Закрытое резюме"
        )
        cls.application = JobApplication.objects.create(
            vacancy=cls.vacancy,
            vacancy_revision=vacancy_revision,
            candidate=cls.candidate,
            resume_version=resume_version,
        )
        cls.conversation = create_job_conversation(cls.application)
        recipients = [cls.employer.pk, cls.candidate.pk, cls.outsider.pk]
        enqueue_event(
            EventTopic.JOB_APPLICATION_CREATED,
            entity_id=cls.application.pk,
            entity_version=1,
            vacancy_id=cls.vacancy.pk,
            application_id=cls.application.pk,
            recipients=recipients,
        )
        enqueue_event(
            EventTopic.VACANCY_CLOSED,
            entity_id=cls.vacancy.pk,
            entity_version=2,
            vacancy_id=cls.vacancy.pk,
            recipients=recipients,
        )
        enqueue_event(
            EventTopic.JOB_MESSAGE_CREATED,
            entity_id=uuid4(),
            entity_version=1,
            vacancy_id=cls.vacancy.pk,
            application_id=cls.application.pk,
            conversation_id=cls.conversation.pk,
            recipients=recipients,
        )
        # A delivery record alone does not give access to another context.
        enqueue_event(
            EventTopic.JOB_MESSAGE_CREATED,
            entity_id=uuid4(),
            entity_version=1,
            vacancy_id=uuid4(),
            application_id=cls.application.pk,
            conversation_id=cls.conversation.pk,
            recipients=recipients,
        )
        publish_pending()

    def read(self, user):
        return [
            (event["type"], event["payload"]) for _, event in read_deliveries(user, 0, limit=20)
        ]

    def test_only_current_job_participants_can_receive_minimal_payloads(self):
        expected = [
            (EventTopic.JOB_APPLICATION_CREATED, {"vacancy_id": str(self.vacancy.pk)}),
            (EventTopic.VACANCY_CLOSED, {}),
            (EventTopic.JOB_MESSAGE_CREATED, {"conversation_id": str(self.conversation.pk)}),
        ]
        self.assertEqual(self.read(self.employer), expected)
        self.assertEqual(self.read(self.candidate), expected)
        self.assertEqual(self.read(self.outsider), [])
        self.assertFalse(Order.objects.exists())

        Restriction.objects.create(
            user=self.candidate,
            kind=RestrictionKind.ACTION,
            action="chat.use",
            reason="Test restriction",
            issued_by=self.outsider,
        )
        self.assertEqual(self.read(self.candidate), expected[:2])

    def test_job_events_reject_order_scope_and_sensitive_payload_fields(self):
        args = {
            "entity_id": self.application.pk,
            "entity_version": 1,
            "recipients": [self.candidate.pk],
            "vacancy_id": self.vacancy.pk,
            "application_id": self.application.pk,
        }
        with self.assertRaises(ValueError):
            enqueue_event(EventTopic.JOB_APPLICATION_CREATED, order_id=uuid4(), **args)
        with self.assertRaises(ValueError):
            enqueue_event(EventTopic.JOB_APPLICATION_CREATED, payload={"resume": "private"}, **args)
        with self.assertRaises(IntegrityError), transaction.atomic():
            OutboxEvent.objects.create(
                topic=EventTopic.JOB_APPLICATION_CREATED,
                order_id=uuid4(),
                entity_id=self.application.pk,
                entity_version=1,
            )
