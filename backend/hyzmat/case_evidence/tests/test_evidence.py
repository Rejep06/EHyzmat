from datetime import timedelta
from io import BytesIO
from pathlib import Path
from time import time
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image, PngImagePlugin
from rest_framework.test import APIClient

from hyzmat.access_control.authentication import ADMIN_SESSION
from hyzmat.access_control.models import (
    Action,
    Appeal,
    Permission,
    Restriction,
    RestrictionKind,
    Role,
    RoleGrant,
    Sanction,
    Scope,
)
from hyzmat.audit.models import AccessLog, AuditEvent
from hyzmat.cases.models import (
    CasePriority,
    CaseReason,
    CaseStatus,
    CaseTarget,
    Complaint,
    DisputeCase,
)
from hyzmat.catalog.models import AssignmentMode, Category, CategoryGroup, PricingModel, Workflow
from hyzmat.communications.models import Message, MessageKind
from hyzmat.communications.services import create_order_conversation
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.jobs.application_models import JobApplication, JobApplicationStatus
from hyzmat.jobs.chat import create_job_conversation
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
from hyzmat.orders.models import Order, OrderAssignment, OrderStatus, SearchRound

from ..models import CaseEvidence, EvidenceStatus
from ..services import purge_case_evidence


def image_bytes(color="blue"):
    buffer = BytesIO()
    info = PngImagePlugin.PngInfo()
    info.add_text("evidence-context", "Original image metadata")
    Image.new("RGB", (8, 8), color=color).save(buffer, format="PNG", pnginfo=info)
    return buffer.getvalue()


def api(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


@override_settings(
    ENVIRONMENT="test",
    HYZMAT_CASE_EVIDENCE_LOCAL_STORAGE=True,
    HYZMAT_CASE_EVIDENCE_CLAMD_SOCKET=None,
    HYZMAT_CASE_EVIDENCE_RETENTION_DAYS=30,
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "stage7-evidence",
        }
    },
)
class CaseEvidenceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.reporter = users.create(phone="+99361125001")
        cls.respondent = users.create(phone="+99361125002")
        cls.staff = users.create(phone="+99361125003")
        cls.outsider = users.create(phone="+99361125004")
        cls.complaint = Complaint.objects.create(
            reporter=cls.reporter,
            reported_user=cls.respondent,
            target_type=CaseTarget.ACCOUNT,
            reason=CaseReason.GENERAL,
            priority=CasePriority.STANDARD,
            description="Описание обращения",
            desired_resolution="Разобрать ситуацию",
        )
        cls.dispute = DisputeCase.objects.create(
            complaint=cls.complaint,
            status=CaseStatus.TRIAGE,
            assigned_to=cls.staff,
            deadline_at=timezone.now() + timedelta(days=1),
            respondent_visible_at=timezone.now(),
        )
        scope = Scope.objects.create()
        cls.grant = RoleGrant.objects.create(user=cls.staff, role=Role.SUPPORT, scope=scope)
        cls.grant.permissions.add(
            Permission.objects.get_or_create(code=Action.COMPLAINTS_REVIEW)[0]
        )

    def setUp(self):
        cache.clear()
        self.owner = api(self.reporter)
        self.peer = api(self.respondent)
        self.admin = api(self.staff)
        self.other = api(self.outsider)
        self.path = f"/api/v1/complaints/{self.complaint.pk}/evidence"
        self.staff_path = f"/api/v1/admin/complaints/{self.complaint.pk}/evidence"

    def initiate(self, data, *, path=None, key=None, **changes):
        return self.owner.post(
            path or self.path,
            {
                "client_upload_id": str(key or uuid4()),
                "content_type": "image/png",
                "size_bytes": len(data),
                **changes,
            },
            format="json",
        )

    def send_image(self, upload_id, data, *, media_type="image/png", client=None):
        return (client or self.owner).put(
            f"{self.path}/{upload_id}/content",
            {"file": SimpleUploadedFile("private-name.png", data, content_type=media_type)},
            format="multipart",
        )

    def finalize(self, upload_id):
        return self.owner.post(f"{self.path}/{upload_id}/finalize")

    def finalized_image(self):
        data = image_bytes()
        new = self.initiate(data)
        self.assertEqual(new.status_code, 201, new.content)
        evidence_id = new.data["id"]
        uploaded = self.send_image(evidence_id, data)
        self.assertEqual(uploaded.status_code, 200, uploaded.content)
        finalized = self.finalize(evidence_id)
        self.assertEqual(finalized.status_code, 200, finalized.content)
        return evidence_id, data

    def grant_staff_access(self, *actions, mfa=False):
        for action in actions:
            self.grant.permissions.add(Permission.objects.get_or_create(code=action)[0])
        if mfa:
            session = self.admin.session
            session[ADMIN_SESSION] = {"reauthenticated_at": int(time())}
            session.save()

    def test_staged_original_file_and_idempotency(self):
        content = image_bytes()
        key = uuid4()
        started = self.initiate(content, key=key)
        self.assertEqual(started.status_code, 201, started.content)
        evidence_id = started.data["id"]
        self.assertEqual(started.data["status"], EvidenceStatus.INITIATED)
        self.assertEqual(started.headers["ETag"], '"1"')
        self.assertEqual(self.initiate(content, key=key).data["id"], evidence_id)
        conflict = self.initiate(content, key=key, size_bytes=len(content) + 1)
        self.assertEqual(conflict.data["error"]["code"], "IDEMPOTENCY_CONFLICT")
        url = f"{self.path}/{evidence_id}/content"
        self.assertEqual(self.owner.get(url).status_code, 404)
        self.assertEqual(self.finalize(evidence_id).data["error"]["code"], "INVALID_TRANSITION")
        self.assertEqual(self.send_image(evidence_id, content, client=self.peer).status_code, 404)
        uploaded = self.send_image(evidence_id, content)
        self.assertEqual(uploaded.status_code, 200, uploaded.content)
        self.assertEqual(uploaded.data["status"], EvidenceStatus.UPLOADED)
        self.assertEqual(uploaded.data["scan_result"], "SYNTHETIC")
        self.assertEqual(self.send_image(evidence_id, content).headers["ETag"], '"2"')
        self.assertEqual(self.owner.get(url).status_code, 404)
        finalized = self.finalize(evidence_id)
        self.assertEqual(finalized.status_code, 200, finalized.content)
        self.assertEqual(finalized.data["status"], EvidenceStatus.FINALIZED)
        self.assertEqual(self.finalize(evidence_id).headers["ETag"], '"3"')
        self.assertEqual(AuditEvent.objects.filter(action="case.evidence.finalized").count(), 1)

        got = self.owner.get(url, HTTP_ACCEPT="image/png")
        self.assertEqual(got.status_code, 200)
        self.assertEqual(got.headers["Cache-Control"], "private, no-store")
        self.assertEqual(got.headers["X-Content-Type-Options"], "nosniff")
        self.assertTrue(got.headers["Content-Disposition"].startswith("attachment;"))
        self.assertEqual(b"".join(got.streaming_content), content)
        self.assertEqual(self.peer.get(url).status_code, 404)
        self.assertEqual(self.peer.get(self.path).data["results"], [])
        self.assertEqual(self.other.get(self.path).status_code, 404)

    def test_invalid_content_and_failed_provider_never_finalize(self):
        original = image_bytes()
        bad = original + b"invalid-trailer" + original[-12:]
        created = self.initiate(bad)
        evidence_id = created.data["id"]
        wrong_type = self.send_image(evidence_id, bad, media_type="application/octet-stream")
        self.assertEqual(wrong_type.status_code, 415)
        malformed = self.send_image(evidence_id, bad)
        self.assertEqual(malformed.status_code, 400)
        self.assertEqual(self.finalize(evidence_id).status_code, 409)
        self.assertIsNone(CaseEvidence.objects.get(pk=evidence_id).content)

        with self.settings(HYZMAT_CASE_EVIDENCE_CLAMD_SOCKET=Path("/no-such-clamd.sock")):
            new = self.initiate(original).data["id"]
            self.assertEqual(self.send_image(new, original).status_code, 503)
            self.assertIsNone(CaseEvidence.objects.get(pk=new).content)
        with self.settings(ENVIRONMENT="production"):
            disabled = self.initiate(original)
            self.assertEqual(disabled.status_code, 503)
            self.assertEqual(disabled.data["error"]["code"], "PROVIDER_UNAVAILABLE")

    def test_synthetic_pending_evidence_requires_rescan_after_scanner_is_configured(self):
        content = image_bytes()
        evidence_id = self.initiate(content).data["id"]
        first = self.send_image(evidence_id, content)
        self.assertEqual(first.data["scan_result"], "SYNTHETIC")
        with self.settings(HYZMAT_PRIVATE_FILES_CLAMD_LOOPBACK_PORT=3310):
            self.assertEqual(self.finalize(evidence_id).status_code, 409)
            with patch("hyzmat.integrations.private_files._exchange", return_value=b"stream: OK\0"):
                rescanned = self.send_image(evidence_id, content)
                self.assertEqual(rescanned.status_code, 200)
                self.assertEqual(rescanned.headers["ETag"], '"3"')
                self.assertEqual(rescanned.data["scan_result"], "CLEAN")
                self.assertEqual(self.send_image(evidence_id, content).headers["ETag"], '"3"')
            final = self.finalize(evidence_id)
            self.assertEqual(final.status_code, 200)
            self.assertEqual(final.data["scan_result"], "CLEAN")

    def test_assigned_evidence_grant_mfa_and_reason_audited(self):
        evidence_id, content = self.finalized_image()
        url = f"{self.staff_path}/{evidence_id}/content"
        self.assertEqual(self.admin.get(url).status_code, 404)
        self.grant_staff_access(Action.COMPLAINTS_EVIDENCE_READ)
        denied = self.admin.get(url, HTTP_X_ACCESS_REASON="Resolve conflicting accounts")
        self.assertEqual(denied.data["error"]["code"], "ADMIN_REAUTH_REQUIRED")
        self.grant_staff_access(mfa=True)
        self.assertEqual(self.admin.get(url).status_code, 400)
        access = self.admin.get(url, HTTP_X_ACCESS_REASON="Resolve conflicting accounts")
        self.assertEqual(b"".join(access.streaming_content), content)
        log = AccessLog.objects.get(event__action="case.evidence.downloaded")
        self.assertEqual(log.case_id, self.complaint.pk)
        self.assertEqual(log.event.target_id, CaseEvidence.objects.get(pk=evidence_id).pk)
        self.assertEqual(log.reason, "Resolve conflicting accounts")
        listing = self.admin.get(self.staff_path, HTTP_X_ACCESS_REASON="Review file inventory")
        self.assertEqual(listing.data["results"][0]["id"], evidence_id)
        self.assertEqual(listing.data["results"][0]["owner_id"], str(self.reporter.pk))
        self.assertTrue(AccessLog.objects.filter(event__action="case.evidence.listed").exists())
        DisputeCase.objects.filter(pk=self.dispute.pk).update(assigned_to=self.outsider)
        self.assertEqual(
            self.admin.get(url, HTTP_X_ACCESS_REASON="Old assignment").status_code, 404
        )

    def test_sanction_appeal_reviewer_can_download_only_linked_evidence(self):
        evidence_id, _ = self.finalized_image()
        other_evidence_id, _ = self.finalized_image()
        grant = RoleGrant.objects.create(
            user=self.outsider, role=Role.MODERATOR, scope=self.grant.scope
        )
        grant.permissions.add(
            *[
                Permission.objects.get_or_create(code=action)[0]
                for action in (Action.COMPLAINTS_EVIDENCE_READ, Action.RESTRICTION_APPEALS_REVIEW)
            ]
        )
        session = self.other.session
        session[ADMIN_SESSION] = {"reauthenticated_at": int(time())}
        session.save()

        sanction = Restriction.objects.create(
            user=self.respondent,
            kind=RestrictionKind.SANCTION,
            issued_by=self.staff,
            sanction=Sanction.PERMANENT_RESTRICTION,
            reason="Case decision",
            case=self.complaint,
            evidence_id=evidence_id,
        )
        appeal = Appeal.objects.create(
            restriction=sanction,
            submitted_by=self.respondent,
            statement="Contest decision",
            reviewer=self.outsider,
            status=Appeal.Status.UNDER_REVIEW,
        )
        headers = {"HTTP_X_ACCESS_REASON": "Review the submitted appeal"}
        access = self.other.get(f"{self.staff_path}/{evidence_id}/content", **headers)
        self.assertEqual(access.status_code, 200)
        self.assertEqual(self.other.get(self.staff_path, **headers).status_code, 404)
        self.assertEqual(
            self.other.get(f"{self.staff_path}/{other_evidence_id}/content", **headers).status_code,
            404,
        )
        log = AccessLog.objects.get(event__action="case.evidence.downloaded")
        self.assertEqual(log.event.actor_id, self.outsider.pk)
        Appeal.objects.filter(pk=appeal.pk).update(status=Appeal.Status.REJECTED)
        self.assertEqual(
            self.other.get(f"{self.staff_path}/{evidence_id}/content", **headers).status_code,
            404,
        )

    def test_pending_expiry_and_legal_hold_retention(self):
        evidence_id, _ = self.finalized_image()
        pending_id = self.initiate(image_bytes()).data["id"]
        CaseEvidence.objects.filter(pk=pending_id).update(
            upload_expires_at=timezone.now() - timedelta(minutes=1)
        )
        self.assertEqual(
            self.send_image(pending_id, image_bytes()).data["error"]["code"], "UPLOAD_EXPIRED"
        )

        self.grant_staff_access(Action.COMPLAINTS_EVIDENCE_HOLD, mfa=True)
        until = timezone.now() + timedelta(days=1)
        url = f"{self.staff_path}/{evidence_id}/hold"
        stale = self.admin.put(
            url,
            {"hold_until": until.isoformat()},
            format="json",
            HTTP_IF_MATCH='"1"',
            HTTP_X_ACCESS_REASON="Preserve contested image",
        )
        self.assertEqual(stale.status_code, 412)
        hold = self.admin.put(
            url,
            {"hold_until": until.isoformat()},
            format="json",
            HTTP_IF_MATCH='"3"',
            HTTP_X_ACCESS_REASON="Preserve contested image",
        )
        self.assertEqual(hold.status_code, 200, hold.content)
        DisputeCase.objects.filter(pk=self.dispute.pk).update(
            status=CaseStatus.RESOLVED,
            updated_at=timezone.now() - timedelta(days=31),
        )
        self.assertEqual(purge_case_evidence(), 1)
        self.assertEqual(CaseEvidence.objects.get(pk=pending_id).status, EvidenceStatus.PURGED)
        self.assertEqual(self.owner.get(f"{self.path}/{evidence_id}/content").status_code, 200)
        release = self.admin.put(
            url,
            {"hold_until": None},
            format="json",
            HTTP_IF_MATCH='"4"',
            HTTP_X_ACCESS_REASON="Preservation need ended",
        )
        self.assertEqual(release.status_code, 200, release.content)
        self.assertEqual(self.owner.get(f"{self.path}/{evidence_id}/content").status_code, 404)
        self.assertEqual(purge_case_evidence(), 1)
        self.assertEqual(purge_case_evidence(), 0)
        tombstone = CaseEvidence.objects.get(pk=evidence_id)
        self.assertEqual(tombstone.status, EvidenceStatus.PURGED)
        self.assertIsNone(tombstone.content)
        self.assertEqual(tombstone.digest, "")
        self.assertEqual(
            AccessLog.objects.filter(event__action__contains="case.evidence.hold").count(), 2
        )

    def test_pending_restriction_appeal_preserves_relevant_case_evidence(self):
        evidence_id, _ = self.finalized_image()
        DisputeCase.objects.filter(pk=self.dispute.pk).update(
            status=CaseStatus.RESOLVED,
            updated_at=timezone.now() - timedelta(days=40),
        )
        sanction = Restriction.objects.create(
            user=self.respondent,
            kind=RestrictionKind.SANCTION,
            issued_by=self.staff,
            sanction=Sanction.PERMANENT_RESTRICTION,
            reason="Case decision",
            case=self.complaint,
            evidence_id=evidence_id,
        )
        self.assertEqual(purge_case_evidence(), 0)
        appeal = Appeal.objects.create(
            restriction=sanction, submitted_by=self.respondent, statement="Contest decision"
        )
        Restriction.objects.filter(pk=sanction.pk).update(
            starts_at=timezone.now() - timedelta(days=35)
        )
        self.assertEqual(purge_case_evidence(), 0)
        Appeal.objects.filter(pk=appeal.pk).update(status=Appeal.Status.REJECTED)
        self.assertEqual(purge_case_evidence(), 1)
        self.assertEqual(CaseEvidence.objects.get(pk=evidence_id).status, EvidenceStatus.PURGED)

    def test_legacy_account_restriction_keeps_case_evidence_available(self):
        Restriction.objects.create(
            user=self.reporter,
            kind=RestrictionKind.ACCOUNT,
            issued_by=self.staff,
            reason="Account restriction",
        )
        evidence_id, _ = self.finalized_image()
        self.assertEqual(self.owner.get(f"{self.path}/{evidence_id}/content").status_code, 200)

    def test_chat_snapshot_is_exact_case_scoped_and_independent(self):
        region = Region.objects.create(
            code="evidence-region", name_ru="Регион", name_tk="Sebit", kind=RegionKind.VELAYAT
        )
        city = City.objects.create(
            region=region, code="evidence-city", name_ru="Город", name_tk="Şäher"
        )
        group = CategoryGroup.objects.create(
            code="evidence-group", name_ru="Услуги", name_tk="Hyzmatlar"
        )
        category = Category.objects.create(
            group=group,
            code="evidence-category",
            name_ru="Услуга",
            name_tk="Hyzmat",
            workflow=Workflow.HOME_SERVICE,
        )
        order = Order.objects.create(
            client=self.reporter,
            category=category,
            city=city,
            workflow=Workflow.HOME_SERVICE,
            assignment_mode=AssignmentMode.DIRECT,
            pricing_model=PricingModel.FIXED,
            status=OrderStatus.ASSIGNED,
        )
        now = timezone.now()
        search = SearchRound.objects.create(
            order=order,
            number=1,
            assignment_mode=AssignmentMode.DIRECT,
            agreement_version=1,
            started_at=now,
            expires_at=now + timedelta(minutes=5),
            closed_at=now,
        )
        assignment = OrderAssignment.objects.create(
            order=order,
            search_round=search,
            executor=self.respondent,
            assigned_at=now,
        )
        conversation = create_order_conversation(assignment)
        message = Message.objects.create(
            conversation=conversation,
            sender=self.respondent,
            client_message_id=uuid4(),
            sequence=1,
            kind=MessageKind.TEXT,
            text="Текст, представленный в деле",
        )
        order_complaint = Complaint.objects.create(
            reporter=self.reporter,
            reported_user=self.respondent,
            target_type=CaseTarget.ORDER,
            order=order,
            region=region,
            category=category,
            reason=CaseReason.GENERAL,
            priority=CasePriority.STANDARD,
            description="Описание",
            desired_resolution="Обсудить",
        )
        DisputeCase.objects.create(complaint=order_complaint, deadline_at=now + timedelta(days=1))
        wrong = self.owner.post(
            f"{self.path}/messages", {"message_id": str(message.pk)}, format="json"
        )
        self.assertEqual(wrong.status_code, 404)
        path = f"/api/v1/complaints/{order_complaint.pk}/evidence"
        payload = {"message_id": str(message.pk)}
        self.assertEqual(
            self.other.post(f"{path}/messages", payload, format="json").status_code, 404
        )
        snapshot = self.owner.post(f"{path}/messages", payload, format="json")
        self.assertEqual(snapshot.status_code, 201, snapshot.content)
        self.assertEqual(snapshot.data["source_sender_id"], str(self.respondent.pk))
        self.assertEqual(snapshot.data["source_message_id"], str(message.pk))
        self.assertEqual(snapshot.data["scan_result"], "INTERNAL")
        Message.objects.filter(pk=message.pk).update(text="Изменённый текст")
        replay = self.owner.post(f"{path}/messages", payload, format="json")
        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertEqual(replay.data["id"], snapshot.data["id"])
        content = self.owner.get(f"{path}/{snapshot.data['id']}/content")
        self.assertEqual(b"".join(content.streaming_content), message.text.encode())

    def test_job_snapshot_requires_exact_application_and_current_case_access(self):
        region = Region.objects.create(
            code="evidence-jobs-region",
            name_ru="Регион",
            name_tk="Sebit",
            kind=RegionKind.VELAYAT,
        )
        profile = EmployerProfile.objects.create(
            owner=self.respondent,
            kind=EmployerKind.ORGANIZATION,
            display_name="Example Employer",
            region=region,
            status=EmployerStatus.VERIFIED,
        )
        now = timezone.now()
        vacancy = Vacancy.objects.create(
            employer=profile,
            region=region,
            title="Example Vacancy",
            responsibilities="Work",
            workplace_mode=WorkplaceMode.REMOTE,
            employment_type=EmploymentType.FULL_TIME,
            schedule="Weekdays",
            conditions="Remote",
            expires_at=now + timedelta(days=30),
            published_at=now,
            status=VacancyStatus.PUBLISHED,
        )
        revision = VacancyRevision.objects.create(
            vacancy=vacancy,
            revision=1,
            snapshot={"title": vacancy.title},
            created_by=self.respondent,
        )

        def application(candidate):
            resume = CandidateResume.objects.create(candidate=candidate)
            version = CandidateResumeVersion.objects.create(
                resume=resume, version=1, summary="Work history"
            )
            return JobApplication.objects.create(
                candidate=candidate,
                vacancy=vacancy,
                vacancy_revision=revision,
                resume_version=version,
                status=JobApplicationStatus.WITHDRAWN,
            )

        own_application = application(self.reporter)
        other_application = application(self.outsider)
        messages = [
            JobMessage.objects.create(
                conversation=create_job_conversation(item),
                sender=self.respondent,
                client_message_id=uuid4(),
                sequence=1,
                text="Private conversation",
            )
            for item in (own_application, other_application)
        ]
        complaint = Complaint.objects.create(
            reporter=self.reporter,
            reported_user=self.respondent,
            vacancy=vacancy,
            application=own_application,
            target_type=CaseTarget.JOB_APPLICATION,
            region=region,
            reason=CaseReason.SPAM,
            priority=CasePriority.STANDARD,
            description="Сообщение",
            desired_resolution="Проверить переписку",
        )
        DisputeCase.objects.create(complaint=complaint, deadline_at=now + timedelta(days=1))
        path = f"/api/v1/complaints/{complaint.pk}/evidence/messages"
        outsider_payload = {"message_id": str(messages[1].pk)}
        self.assertEqual(self.owner.post(path, outsider_payload, format="json").status_code, 404)
        own_payload = {"message_id": str(messages[0].pk)}
        saved = self.owner.post(path, own_payload, format="json")
        self.assertEqual(saved.status_code, 201, saved.content)
        self.assertEqual(saved.data["source"], "JOB_MESSAGE")
