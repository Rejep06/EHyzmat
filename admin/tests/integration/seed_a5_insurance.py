"""Prepare synthetic records for isolated Stage 9 insurance acceptance tests."""

import runpy
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.utils import timezone
from hyzmat.access_control.models import Permission, Role, RoleGrant
from hyzmat.case_evidence.models import (
    CaseEvidence,
    EvidenceScan,
    EvidenceSource,
    EvidenceStatus,
)
from hyzmat.cases.models import (
    CasePriority,
    CaseReason,
    CaseTarget,
    Complaint,
    DisputeCase,
)
from hyzmat.catalog.models import AssignmentMode, Category, PricingModel, Workflow
from hyzmat.geo.models import City, Region
from hyzmat.home_services.models import (
    AgreementAcceptance,
    AgreementKind,
    AgreementSide,
    OrderAgreement,
)
from hyzmat.insurance import services
from hyzmat.insurance.models import (
    InsurancePartner,
    ProtectionClaim,
    ProtectionIncident,
)
from hyzmat.orders.models import Order, OrderAssignment, OrderStatus, SearchRound

MARKER = "A5 SYNTHETIC INSURANCE ACCEPTANCE"
SYNTHETIC_PARTNER_CODE = "a5-fixture-insurer"
TEST_DB_PREFIXES = ("hyzmat_admin_a1_test", "hyzmat_admin_e2e_", "hyzmat_handoff_")


def _request(user):
    return SimpleNamespace(user=user, request_id=uuid4())


def _times(now):
    return {
        "assigned_at": now - timedelta(days=4),
        "issued_at": now - timedelta(days=3),
        "starts_at": now - timedelta(days=3),
        "ends_at": now - timedelta(hours=2),
        "risk_starts_at": now - timedelta(days=2),
        "occurred_at": now - timedelta(days=1),
    }


def _case(region, category, client, executor, created, png):
    order = Order.objects.create(
        client=client,
        category=category,
        city=City.objects.get(region=region, code=f"{region.code}-city"),
        workflow=Workflow.HOME_SERVICE,
        assignment_mode=AssignmentMode.DIRECT,
        pricing_model=PricingModel.NEGOTIATED,
        status=OrderStatus.ASSIGNED,
        search_round=1,
        active_agreement_version=1,
    )
    round_ = SearchRound.objects.create(
        order=order,
        number=1,
        assignment_mode=AssignmentMode.DIRECT,
        agreement_version=1,
        started_at=created,
        expires_at=created + timedelta(minutes=5),
        closed_at=created,
    )
    OrderAssignment.objects.create(
        order=order, search_round=round_, executor=executor, assigned_at=created
    )
    agreement = OrderAgreement.objects.create(
        order=order,
        version=1,
        kind=AgreementKind.WORK,
        amount_minor=100,
        scope=MARKER,
        snapshot={},
        snapshot_hash=sha256(MARKER.encode()).hexdigest(),
        proposed_by=client,
    )
    with patch("django.utils.timezone.now", return_value=created):
        for actor, side in (
            (client, AgreementSide.CLIENT),
            (executor, AgreementSide.EXECUTOR),
        ):
            AgreementAcceptance.objects.create(
                agreement=agreement, actor=actor, side=side
            )

    now = timezone.now()
    complaint = Complaint.objects.create(
        reporter=client,
        reported_user=executor,
        order=order,
        region=region,
        category=category,
        target_type=CaseTarget.ORDER,
        reason=CaseReason.GENERAL,
        priority=CasePriority.STANDARD,
        description=f"{MARKER} • учебное заявление об ущербе.",
        desired_resolution="Проверка тестового страхового случая.",
    )
    DisputeCase.objects.create(
        complaint=complaint,
        deadline_at=now + timedelta(days=1),
        respondent_visible_at=now,
    )
    # This local fixture starts with a stored clean verdict so the real insurance
    # endpoints can exercise their documented-evidence checks without a scanner.
    evidence = CaseEvidence.objects.create(
        complaint=complaint,
        owner=client,
        client_upload_id=uuid4(),
        source=EvidenceSource.IMAGE_UPLOAD,
        scan_result=EvidenceScan.CLEAN,
        status=EvidenceStatus.FINALIZED,
        content_type="image/png",
        size_bytes=len(png),
        content=png,
        digest=sha256(png).hexdigest(),
        upload_expires_at=now + timedelta(days=1),
        finalized_at=now,
    )
    return order, complaint, evidence


def _policy_payload(order, product, party, evidence, times, reference):
    return {
        "order_id": order.pk,
        "product_id": product.pk,
        "insured_id": party.pk,
        "beneficiary_id": party.pk,
        "external_reference": reference,
        "terms_version": order.active_agreement_version,
        "issued_at": times["issued_at"],
        "starts_at": times["starts_at"],
        "ends_at": times["ends_at"],
        "risk_starts_at": times["risk_starts_at"],
        "evidence_id": evidence.pk,
        "reason": MARKER,
    }


def _cover_product(operator, order, product, client, evidence, times, label):
    policy, _ = services.import_policy(
        _request(operator),
        uuid4(),
        _policy_payload(
            order, product, client, evidence, times, f"A5-FIXTURE-POLICY-{label}"
        ),
    )
    coverage, _ = services.create_coverage(
        operator,
        order.pk,
        uuid4(),
        {
            "policy_id": policy.pk,
            "terms_version": order.active_agreement_version,
            "risk_starts_at": times["risk_starts_at"],
            "risk_ends_at": times["ends_at"],
            "evidence_id": evidence.pk,
            "reason": MARKER,
        },
        order.status_version,
        request=_request(operator),
    )
    return policy, coverage


def _file_claim(client, coverage, complaint, times):
    incident = ProtectionIncident.objects.create(
        order=coverage.order, risk_code="damage", occurred_at=times["occurred_at"]
    )
    return ProtectionClaim.objects.create(
        coverage=coverage,
        incident=incident,
        claimant=client,
        complaint=complaint,
        statement=f"{MARKER} • изолированное заявление для проверки API.",
        recorded_at=timezone.now() - timedelta(hours=1),
    )


def _json_payload(payload):
    return {
        key: value
        if isinstance(value, (bool, int, str))
        else (value.isoformat() if hasattr(value, "isoformat") else str(value))
        for key, value in payload.items()
    }


@transaction.atomic
def seed_insurance(fixture, actors):
    db = connection.settings_dict
    if (
        settings.ENVIRONMENT != "test"
        or db["HOST"] not in {"localhost", "127.0.0.1", "::1"}
        or not db["NAME"].startswith(TEST_DB_PREFIXES)
        or not settings.HYZMAT_CASE_EVIDENCE_LOCAL_STORAGE
        or settings.HYZMAT_INSURANCE_BACKEND != "disabled"
    ):
        raise RuntimeError(
            "A5 insurance fixture requires an isolated test database and disabled adapter"
        )
    if (
        "insurance" in fixture
        or InsurancePartner.objects.filter(code=SYNTHETIC_PARTNER_CODE).exists()
    ):
        raise RuntimeError("Use a fresh fixture to seed A5 insurance")

    base = Path(__file__).parent
    a1 = runpy.run_path(str(base / "seed_backend.py"))
    a2 = runpy.run_path(str(base / "seed_a2_a4.py"))
    visible = Region.objects.get(pk=fixture["regions"]["visible"], code="a1-visible")
    outside = Region.objects.get(pk=fixture["regions"]["other"], code="a1-foreign")
    category = Category.objects.get(
        pk=fixture["categories"]["visible"], code="a1-repair"
    )
    users = get_user_model().objects
    owner = users.get(pk=fixture["actors"]["catalog_owner"]["id"])
    owner_grant = RoleGrant.objects.get(user=owner, role=Role.SUPER_ADMIN)
    owner_grant.permissions.add(
        Permission.objects.get_or_create(code=services.CONFIGURE)[0]
    )

    rows = (
        (
            "insurance_operator",
            visible,
            (services.READ, services.MANAGE, services.PAYOUT),
        ),
        (
            "insurance_outside",
            outside,
            (services.READ, services.MANAGE, services.PAYOUT),
        ),
        ("insurance_reader", visible, (services.READ,)),
        ("insurance_appeal_reviewer", visible, (services.READ, services.MANAGE)),
    )
    for index, (label, region, permissions) in enumerate(rows, start=81):
        actor, identity = a2["staff"](
            index,
            permissions,
            grant=a1["add_grant"],
            role=Role.INSURANCE_OPERATOR,
            region=region,
            category=category,
        )
        actors[label] = actor
        fixture["actors"][label] = identity

    operator = actors["insurance_operator"]
    now = timezone.now().replace(second=0, microsecond=0)
    times = _times(now)
    partner, _ = services.create_partner(
        _request(owner),
        uuid4(),
        {
            "code": SYNTHETIC_PARTNER_CODE,
            "display_name": "Учебный страховщик • только изолированный тест",
            "licence_reference": "A5-FIXTURE-NOT-A-REAL-LICENCE",
            "synthetic": False,
            "reason": MARKER,
        },
    )
    product, _ = services.create_product(
        _request(owner),
        uuid4(),
        {
            "partner_id": partner.pk,
            "code": "fixture-repair",
            "display_name": "Учебная программа • только тест",
            "category_id": category.pk,
            "terms_reference": "A5-FIXTURE-NOT-A-REAL-DOCUMENT",
            "risk_codes": ["damage"],
            "required_evidence": "Искусственно созданный учебный документ",
            "report_within_seconds": 259_200,
            "appeal_within_seconds": 259_200,
            "policy_duration_seconds": 259_200,
            "limit_minor": 5_000,
            "valid_from": now - timedelta(days=7),
            "valid_until": now + timedelta(days=7),
            "reason": MARKER,
        },
    )
    png = a1["evidence_png"]().read()
    client, executor, foreign_client, foreign_executor = (
        a2["participant"](index) for index in range(81, 85)
    )
    main_order, complaint, evidence = _case(
        visible, category, client, executor, times["assigned_at"], png
    )
    policy, coverage = _cover_product(
        operator, main_order, product, client, evidence, times, "MAIN"
    )
    claim = _file_claim(client, coverage, complaint, times)
    foreign_order, foreign_complaint, foreign_evidence = _case(
        outside, category, foreign_client, foreign_executor, times["assigned_at"], png
    )
    _, foreign_coverage = _cover_product(
        actors["insurance_outside"],
        foreign_order,
        product,
        foreign_client,
        foreign_evidence,
        times,
        "OUTSIDE",
    )
    foreign_claim = _file_claim(
        foreign_client, foreign_coverage, foreign_complaint, times
    )
    appeal_order, appeal_complaint, appeal_evidence = _case(
        visible, category, client, executor, times["assigned_at"], png
    )
    _, appeal_coverage = _cover_product(
        operator, appeal_order, product, client, appeal_evidence, times, "APPEAL"
    )
    appeal_claim = _file_claim(client, appeal_coverage, appeal_complaint, times)
    appeal_claim, _ = services.refer_claim(
        _request(operator),
        appeal_claim.pk,
        uuid4(),
        appeal_claim.version,
        {
            "evidence_id": appeal_evidence.pk,
            "external_reference": "A5-FIXTURE-APPEAL-ORIGINAL-REFERRAL",
            "referred_at": now - timedelta(minutes=45),
            "reason": MARKER,
        },
    )
    appeal_claim, _ = services.decide_claim(
        _request(operator),
        appeal_claim.pk,
        uuid4(),
        appeal_claim.version,
        {
            "evidence_id": appeal_evidence.pk,
            "decision_reference": "A5-FIXTURE-APPEAL-ORIGINAL-DECISION",
            "approved": False,
            "decided_at": now - timedelta(minutes=40),
            "reason": MARKER,
        },
    )
    appeal_claim, _ = services.appeal_claim(
        client, appeal_claim.pk, uuid4(), appeal_claim.version, "Учебная апелляция"
    )

    fixture["insurance"] = {
        "claim_id": str(claim.pk),
        "claim_version": claim.version,
        "appeal_claim_id": str(appeal_claim.pk),
        "appeal_claim_version": appeal_claim.version,
        "appeal_evidence_id": str(appeal_evidence.pk),
        "other_claim_id": str(foreign_claim.pk),
        "complaint_id": str(complaint.pk),
        "evidence_id": str(evidence.pk),
        "order_id": str(main_order.pk),
        "category_id": str(category.pk),
        "product_id": str(product.pk),
        "partner_id": str(partner.pk),
        "policy_id": str(policy.pk),
        "coverage_id": str(coverage.pk),
        "insured_id": str(client.pk),
        "order_version": main_order.status_version,
        "terms_version": main_order.active_agreement_version,
        "policy_import": _json_payload(
            _policy_payload(
                main_order, product, client, evidence, times, "A5-FIXTURE-MANUAL-IMPORT"
            )
        ),
        "coverage_import_times": _json_payload(
            {
                "risk_starts_at": times["risk_starts_at"],
                "risk_ends_at": times["ends_at"],
            }
        ),
    }
    return fixture["insurance"]
