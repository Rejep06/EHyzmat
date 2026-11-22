from datetime import timedelta
from hashlib import blake2b, sha256
from json import dumps
from uuid import NAMESPACE_URL, uuid5

from django.core.serializers.json import DjangoJSONEncoder
from django.db import IntegrityError, connection, transaction
from django.db.models import Count, DurationField, ExpressionWrapper, F, Q, Value
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted, require_permission, scoped_queryset
from hyzmat.access_control.models import Role
from hyzmat.appointments.booking_models import AppointmentBooking, BookingRevision
from hyzmat.audit.services import record_admin_action
from hyzmat.case_evidence.models import EvidenceScan, EvidenceSource
from hyzmat.case_evidence.services import admin_evidence
from hyzmat.cases.models import Complaint
from hyzmat.cases.services import visible_complaints
from hyzmat.catalog.models import Category, Workflow
from hyzmat.core.errors import DomainError
from hyzmat.notifications.events import enqueue_event
from hyzmat.orders.models import Order, OrderStatus
from hyzmat.orders.queries import get_visible_order

from . import providers
from .models import (
    ClaimAppeal,
    ClaimAppealReferral,
    ClaimReferral,
    ClaimStatus,
    ExternalPayoutReference,
    InsuranceCommand,
    InsurancePartner,
    InsuranceProductVersion,
    InsurerDecision,
    OrderCoverageSnapshot,
    PolicyReference,
    ProtectionClaim,
    ProtectionIncident,
)

CONFIGURE = "insurance.configure"
MANAGE = "insurance.cases.manage"
READ = "insurance.cases.read"
PAYOUT = "insurance.payouts.record"
INSURANCE_ROLES = (Role.SUPER_ADMIN, Role.INSURANCE_OPERATOR)
ORDER_WORKFLOWS = (Workflow.TAXI, Workflow.DELIVERY, Workflow.HOME_SERVICE, Workflow.APPOINTMENT)
PRE_RISK_STATUSES = (OrderStatus.ASSIGNED, OrderStatus.EN_ROUTE, OrderStatus.ARRIVED)
TERMINAL_ORDERS = (OrderStatus.COMPLETED, OrderStatus.CANCELLED, OrderStatus.EXPIRED)
ORDER_TERMS = {
    Workflow.TAXI: "taxi_agreements",
    Workflow.DELIVERY: "delivery_agreements",
    Workflow.HOME_SERVICE: "agreements",
}


def not_confirmed():
    return DomainError(
        "PROTECTION_NOT_CONFIRMED", "Защита по указанным условиям не подтверждена.", status_code=409
    )


def transition_error():
    return DomainError(
        "INVALID_TRANSITION", "Действие недоступно в текущем состоянии.", status_code=409
    )


def scope(order):
    return {"region_id": order.city.region_id, "category_id": order.category_id}


def permitted_order(actor, order_id, permission=MANAGE, *, lock=False):
    orders = scoped_queryset(
        Order.objects.filter(workflow__in=ORDER_WORKFLOWS),
        actor,
        permission,
        roles=INSURANCE_ROLES,
        region_field="city__region_id",
        category_field="category_id",
    ).select_related("city")
    if lock:
        orders = orders.select_for_update(of=("self",), no_key=True)
    return get_object_or_404(orders, pk=order_id)


def visible_policies(user):
    if not user or not user.is_authenticated or not user.is_active:
        return PolicyReference.objects.none()
    policies = PolicyReference.objects.filter(Q(insured=user) | Q(beneficiary=user))
    return policies if providers.test_mode() else policies.filter(partner__synthetic=False)


def visible_coverages(user):
    return OrderCoverageSnapshot.objects.filter(policy_id__in=visible_policies(user).values("pk"))


def visible_claims(user):
    return ProtectionClaim.objects.filter(
        claimant=user, coverage_id__in=visible_coverages(user).values("pk")
    )


def staff_claims(user, permission=READ):
    claims = scoped_queryset(
        ProtectionClaim.objects.exclude(Q(claimant=user) | Q(coverage__policy__insured=user)),
        user,
        permission,
        roles=INSURANCE_ROLES,
        region_field="coverage__order__city__region_id",
        category_field="coverage__order__category_id",
    )
    return (
        claims
        if providers.test_mode()
        else claims.filter(coverage__policy__partner__synthetic=False)
    )


def claims_allowed(user, *, region_id=None, category_id=None):
    now = timezone.now()
    report_period = ExpressionWrapper(
        Value(timedelta(seconds=1)) * F("policy__product__report_within_seconds"),
        output_field=DurationField(),
    )
    candidates = visible_coverages(user).filter(
        risk_starts_at__lte=now,
        risk_ends_at__gt=now - report_period,
        policy__beneficiary=user,
    )
    if region_id is not None:
        candidates = candidates.filter(order__city__region_id=region_id)
    if category_id is not None:
        candidates = candidates.filter(order__category_id=category_id)
    return candidates.exists()


def _expected(current, expected):
    if current != expected:
        raise DomainError(
            "STALE_VERSION",
            "Версия объекта изменилась.",
            status_code=412,
            fields={"version": current},
        )


@transaction.atomic
def _execute(actor, operation, key, data, queryset, apply):
    lock_data = f"hyzmat.insurance:{actor.pk}:{operation}".encode()
    lock = int.from_bytes(blake2b(lock_data, digest_size=8).digest(), "big", signed=True)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [lock])
    digest = sha256(dumps(data, cls=DjangoJSONEncoder, sort_keys=True).encode()).hexdigest()
    commands = InsuranceCommand.objects.filter(actor=actor, operation=operation)
    prior = commands.filter(key=key).first()
    if prior:
        if prior.payload_digest != digest:
            raise DomainError(
                "IDEMPOTENCY_CONFLICT", "Ключ уже использован с другими данными.", status_code=409
            )
        return get_object_or_404(queryset, pk=prior.object_id), False
    if commands.filter(recorded_at__gt=timezone.now() - timedelta(minutes=1)).count() >= 10:
        raise DomainError(
            "RATE_LIMITED", "Превышен лимит операций.", status_code=429, retryable=True
        )
    try:
        with transaction.atomic():
            result = apply()
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.__cause__, "diag", None), "constraint_name", "") or ""
        if not constraint.startswith("insurance_"):
            raise
        raise transition_error() from exc
    commands.create(
        actor=actor, operation=operation, key=key, payload_digest=digest, object_id=result.pk
    )
    return result, True


def _document(actor, order, evidence_id, *, synthetic, complaint_id=None):
    complaint = Complaint.objects.filter(order=order, caseevidence__pk=evidence_id).first()
    if complaint is None or (complaint_id is not None and complaint.pk != complaint_id):
        raise NotFound()
    if actor.pk in {complaint.reporter_id, complaint.reported_user_id}:
        raise DomainError(
            "FORBIDDEN_SCOPE", "Участник дела не подтверждает документ.", status_code=403
        )
    accepted = [EvidenceScan.CLEAN]
    if synthetic and providers.test_mode():
        accepted.append(EvidenceScan.SYNTHETIC)
    evidence = get_object_or_404(
        admin_evidence(complaint.pk)
        .filter(source=EvidenceSource.IMAGE_UPLOAD, scan_result__in=accepted)
        .select_for_update(of=("self",), no_key=True),
        pk=evidence_id,
    )
    return {"evidence": evidence, "evidence_digest": evidence.digest, "confirmed_by": actor}


def _publish(coverage, actor):
    enqueue_event(
        "coverage.updated",
        order_id=coverage.order_id,
        entity_id=coverage.pk,
        entity_version=coverage.version,
        recipients={coverage.policy.insured_id, coverage.policy.beneficiary_id},
        actor_id=actor.pk,
    )


def create_partner(request, key, fields):
    actor = request.user
    require_permission(actor, CONFIGURE, roles=(Role.SUPER_ADMIN,))
    if fields["synthetic"] and not providers.test_mode():
        raise providers.provider_unavailable()

    def apply():
        values = dict(fields)
        reason = values.pop("reason")
        partner = InsurancePartner.objects.create(recorded_by=actor, **values)
        record_admin_action(
            request, "insurance.partner.record", "InsurancePartner", partner.pk, reason
        )
        return partner

    return _execute(actor, "partner.record", key, fields, InsurancePartner.objects.all(), apply)


def create_product(request, key, fields):
    actor = request.user
    require_permission(actor, CONFIGURE, roles=(Role.SUPER_ADMIN,))

    def apply():
        values = dict(fields)
        reason = values.pop("reason")
        partner_id = values.pop("partner_id")
        partner = get_object_or_404(InsurancePartner.objects.select_for_update(), pk=partner_id)
        if partner.synthetic and not providers.test_mode():
            raise providers.provider_unavailable()
        get_object_or_404(
            Category.objects.filter(workflow__in=ORDER_WORKFLOWS), pk=values["category_id"]
        )
        version = (
            InsuranceProductVersion.objects.filter(partner=partner, code=values["code"])
            .order_by("-version")
            .values_list("version", flat=True)
            .first()
        ) or 0
        product = InsuranceProductVersion.objects.create(
            partner=partner, approved_by=actor, version=version + 1, **values
        )
        record_admin_action(
            request, "insurance.product.approve", "InsuranceProductVersion", product.pk, reason
        )
        return product

    return _execute(
        actor, "product.approve", key, fields, InsuranceProductVersion.objects.all(), apply
    )


def request_test_policy(actor, key, product_id):
    def apply():
        now = timezone.now()
        current = providers.adapter()
        product = get_object_or_404(
            current.get_products(now).select_related("partner"), pk=product_id
        )
        if is_restricted(actor, "insurance.policies.request", category_id=product.category_id):
            raise DomainError("FORBIDDEN_SCOPE", "Действие ограничено.", status_code=403)
        request_id = uuid5(NAMESPACE_URL, f"hyzmat.insurance:{actor.pk}:{key}")
        result = current.request_policy(request_id, product, now)
        return PolicyReference.objects.create(
            product=product,
            partner=product.partner,
            insured=actor,
            beneficiary=actor,
            external_reference=result.external_reference,
            issued_at=result.issued_at,
            starts_at=result.starts_at,
            ends_at=result.ends_at,
        )

    return _execute(
        actor, "policy.request", key, {"product_id": product_id}, visible_policies(actor), apply
    )


def _parties_at(order, version, at):
    if order.workflow == Workflow.APPOINTMENT:
        revision = (
            BookingRevision.objects.select_related("resource", "booking__service__branch__provider")
            .filter(booking__order=order, version=version, created_at__lte=at)
            .filter(Q(superseded_at__isnull=True) | Q(superseded_at__gt=at))
            .first()
        )
        cancelled = order.events.filter(
            type__in=("appointment.cancelled", "appointment.no_show"), occurred_at__lte=at
        ).exists()
        if revision and not cancelled and revision.starts_at <= at < revision.ends_at:
            provider = revision.booking.service.branch.provider.owner_id
            return {order.client_id, provider, revision.resource.executor_id} - {None}
        return set()
    terms = getattr(order, ORDER_TERMS[order.workflow])
    effective = (
        terms.filter(
            version__gte=version, rejected_at__isnull=True, acceptances__accepted_at__lte=at
        )
        .annotate(accepted_count=Count("acceptances__side", distinct=True))
        .filter(accepted_count=2)
        .order_by("-version")
        .values_list("version", flat=True)
        .first()
    )
    if effective != version:
        return set()
    executor = (
        order.assignments.filter(assigned_at__lte=at)
        .filter(Q(released_at__isnull=True) | Q(released_at__gt=at))
        .values_list("executor_id", flat=True)
        .first()
    )
    return {order.client_id, executor} - {None} if executor else set()


def _terms_version(order):
    if order.workflow == Workflow.APPOINTMENT:
        return (
            AppointmentBooking.objects.filter(order=order)
            .values_list("revision", flat=True)
            .first()
        )
    return order.active_agreement_version


def import_policy(request, key, fields):
    actor = request.user
    order_id = fields["order_id"]
    permitted_order(actor, order_id)

    def apply():
        values = dict(fields)
        reason = values.pop("reason")
        values.pop("order_id")
        version = values.pop("terms_version")
        risk_start = values.pop("risk_starts_at")
        evidence_id = values.pop("evidence_id")
        order = permitted_order(actor, order_id, lock=True)
        product = get_object_or_404(
            InsuranceProductVersion.objects.select_related("partner").filter(
                category_id=order.category_id,
                partner__synthetic=False,
                valid_from__lte=values["issued_at"],
                valid_until__gt=values["issued_at"],
            ),
            pk=values.pop("product_id"),
        )
        parties = _parties_at(order, version, risk_start)
        if (
            values["issued_at"] > timezone.now()
            or not values["issued_at"] <= values["starts_at"] < values["ends_at"]
            or not values["starts_at"] <= risk_start < values["ends_at"]
            or values["insured_id"] not in parties
            or values["beneficiary_id"] not in parties
            or actor.pk in {values["insured_id"], values["beneficiary_id"]}
        ):
            raise not_confirmed()
        document = _document(actor, order, evidence_id, synthetic=False)
        policy = PolicyReference.objects.create(
            product=product, partner=product.partner, source_order=order, **document, **values
        )
        record_admin_action(
            request, "insurance.policy.confirm", "PolicyReference", policy.pk, reason
        )
        return policy

    return _execute(actor, "policy.confirm", key, fields, PolicyReference.objects.all(), apply)


def create_coverage(actor, order_id, key, fields, expected, *, request=None):
    manual = request is not None
    if manual:
        permitted_order(actor, order_id)
    else:
        get_visible_order(order_id, actor, participants_only=True)

    def apply():
        order = (
            permitted_order(actor, order_id, lock=True)
            if manual
            else get_object_or_404(
                Order.objects.select_for_update(of=("self",), no_key=True).select_related("city"),
                pk=order_id,
                workflow__in=ORDER_WORKFLOWS,
            )
        )
        if not manual:
            get_visible_order(order_id, actor, participants_only=True)
        _expected(order.status_version, expected)
        policy = get_object_or_404(
            PolicyReference.objects.select_related("partner", "product"), pk=fields["policy_id"]
        )
        if policy.product.category_id != order.category_id:
            raise not_confirmed()
        if manual:
            if (
                policy.partner.synthetic
                or not policy.confirmed_by_id
                or actor.pk in {policy.insured_id, policy.beneficiary_id}
            ):
                raise not_confirmed()
            starts = fields["risk_starts_at"]
            ends = fields["risk_ends_at"]
            version = fields["terms_version"]
            document = _document(actor, order, fields["evidence_id"], synthetic=False)
        else:
            if not providers.test_mode():
                raise providers.provider_unavailable()
            if is_restricted(actor, "insurance.policies.request", **scope(order)):
                raise DomainError("FORBIDDEN_SCOPE", "Действие ограничено.", status_code=403)
            if not policy.partner.synthetic or policy.insured_id != actor.pk:
                raise NotFound()
            if order.status not in PRE_RISK_STATUSES:
                raise not_confirmed()
            starts = timezone.now()
            ends = policy.ends_at
            version = _terms_version(order)
            document = {}
            if order.workflow == Workflow.APPOINTMENT:
                booking = order.appointment
                if starts > booking.starts_at:
                    raise not_confirmed()
                starts, ends = booking.starts_at, min(ends, booking.ends_at)
        if not version or not policy.starts_at <= starts < ends <= policy.ends_at:
            raise not_confirmed()
        parties = _parties_at(order, version, starts)
        if {policy.insured_id, policy.beneficiary_id} - parties:
            raise not_confirmed()
        coverage = OrderCoverageSnapshot.objects.create(
            policy=policy,
            order=order,
            workflow=order.workflow,
            terms_version=version,
            risk_starts_at=starts,
            risk_ends_at=ends,
            **document,
        )
        if manual:
            record_admin_action(
                request,
                "insurance.coverage.confirm",
                "OrderCoverageSnapshot",
                coverage.pk,
                fields["reason"],
            )
        _publish(coverage, actor)
        return coverage

    queryset = (OrderCoverageSnapshot.objects.all() if manual else visible_coverages(actor)).filter(
        order_id=order_id
    )
    return _execute(
        actor,
        "coverage.confirm" if manual else "coverage.attach.test",
        key,
        {**fields, "order_id": order_id, "expected": expected},
        queryset,
        apply,
    )


def coverage_context(order, now=None):
    now = now or timezone.now()
    version = _terms_version(order)
    parties = (
        _parties_at(order, version, now)
        if version and order.status not in TERMINAL_ORDERS
        else set()
    )
    return now, version, parties


def coverage_state(coverage, context=None):
    if coverage.policy.partner.synthetic:
        return "TEST_ONLY"
    now, version, parties = context or coverage_context(coverage.order)
    if (
        coverage.risk_ends_at <= now
        or coverage.order.status in TERMINAL_ORDERS
        or version != coverage.terms_version
    ):
        return "HISTORICAL"
    if not coverage.confirmed_by_id or not coverage.policy.confirmed_by_id:
        return "NOT_CONFIRMED"
    if coverage.risk_starts_at > now:
        return "PENDING"
    if {coverage.policy.insured_id, coverage.policy.beneficiary_id} - parties:
        return "NOT_CONFIRMED"
    return "CONFIRMED"


def coverage_overview(coverages, order, context):
    now, version, parties = context
    configured = coverages.filter(policy__partner__synthetic=False)
    current = configured.filter(
        terms_version=version,
        risk_ends_at__gt=now,
        confirmed_by_id__isnull=False,
        policy__confirmed_by_id__isnull=False,
    )
    if order.status not in TERMINAL_ORDERS:
        if current.filter(
            risk_starts_at__lte=now,
            policy__insured_id__in=parties,
            policy__beneficiary_id__in=parties,
        ).exists():
            return "CONFIRMED"
        if current.filter(risk_starts_at__gt=now).exists():
            return "PENDING"
    if coverages.filter(policy__partner__synthetic=True).exists():
        return "TEST_ONLY"
    if configured.exists() and (
        order.status in TERMINAL_ORDERS
        or configured.filter(Q(risk_ends_at__lte=now) | ~Q(terms_version=version)).exists()
    ):
        return "HISTORICAL"
    return "NOT_CONFIRMED"


def create_claim(actor, key, fields):
    coverage_id = fields["coverage_id"]
    get_object_or_404(visible_coverages(actor).filter(policy__beneficiary=actor), pk=coverage_id)

    def apply():
        coverage = get_object_or_404(
            visible_coverages(actor)
            .filter(policy__beneficiary=actor)
            .select_related("policy__product", "policy__partner", "order__city"),
            pk=coverage_id,
        )
        order = Order.objects.select_for_update(no_key=True).get(pk=coverage.order_id)
        if is_restricted(actor, "claims.create", **scope(coverage.order)):
            raise DomainError("FORBIDDEN_SCOPE", "Действие ограничено.", status_code=403)
        occurred = fields["occurred_at"]
        product = coverage.policy.product
        now = timezone.now()
        if (
            not coverage.risk_starts_at <= occurred < coverage.risk_ends_at
            or not occurred <= now <= occurred + timedelta(seconds=product.report_within_seconds)
            or fields["risk_code"] not in product.risk_codes
            or {coverage.policy.insured_id, coverage.policy.beneficiary_id}
            - _parties_at(order, coverage.terms_version, occurred)
            or not (
                (coverage.policy.partner.synthetic and providers.test_mode())
                or (coverage.confirmed_by_id and coverage.policy.confirmed_by_id)
            )
        ):
            raise not_confirmed()
        complaint_id = fields.get("complaint_id")
        if complaint_id:
            get_object_or_404(visible_complaints(actor).filter(order_id=order.pk), pk=complaint_id)
        incident, _ = ProtectionIncident.objects.get_or_create(
            order=order, risk_code=fields["risk_code"], occurred_at=occurred.replace(microsecond=0)
        )
        return ProtectionClaim.objects.create(
            coverage=coverage,
            incident=incident,
            claimant=actor,
            complaint_id=complaint_id,
            statement=fields["statement"],
        )

    return _execute(actor, "claim.file", key, fields, visible_claims(actor), apply)


def appeal_claim(actor, claim_id, key, expected, statement):
    queryset = visible_claims(actor).filter(pk=claim_id)
    get_object_or_404(queryset)

    def apply():
        claim = get_object_or_404(
            queryset.select_for_update(of=("self",)).select_related("coverage__policy__product")
        )
        _expected(claim.version, expected)
        if claim.status != ClaimStatus.REJECTED or ClaimAppeal.objects.filter(claim=claim).exists():
            raise transition_error()
        deadline_seconds = claim.coverage.policy.product.appeal_within_seconds
        original = claim.decisions.get(sequence=1)
        if not deadline_seconds or (
            timezone.now() > original.decided_at + timedelta(seconds=deadline_seconds)
        ):
            raise DomainError("APPEAL_WINDOW_CLOSED", "Срок апелляции закрыт.", status_code=409)
        ClaimAppeal.objects.create(claim=claim, statement=statement)
        return _update(claim, ClaimStatus.APPEALED)

    return _execute(
        actor,
        "claim.appeal",
        key,
        {"claim_id": claim_id, "expected": expected, "statement": statement},
        queryset,
        apply,
    )


def _update(claim, new_status):
    claim.status = new_status
    claim.version += 1
    claim.save(update_fields=("status", "version"))
    return claim


def refer_claim(request, claim_id, key, expected, fields):
    actor = request.user
    queryset = staff_claims(actor, MANAGE).filter(pk=claim_id)
    get_object_or_404(queryset)

    def apply():
        claim = get_object_or_404(
            queryset.select_for_update(of=("self",)).select_related(
                "coverage__policy__partner", "coverage__order"
            )
        )
        _expected(claim.version, expected)
        partner = claim.coverage.policy.partner
        appeal = claim.status == ClaimStatus.APPEALED
        if claim.status not in (ClaimStatus.FILED, ClaimStatus.APPEALED):
            raise transition_error()
        if fields.get("evidence_id"):
            document = _document(
                actor,
                claim.coverage.order,
                fields["evidence_id"],
                synthetic=partner.synthetic,
                complaint_id=claim.complaint_id,
            )
            reference = fields["external_reference"]
            referred_at = fields["referred_at"]
            earliest = claim.appeal.recorded_at if appeal else claim.recorded_at
            if not earliest <= referred_at <= timezone.now():
                raise DomainError("BAD_REQUEST", "Недопустимая дата передачи.")
        elif partner.synthetic and providers.test_mode() and not appeal:
            document = {}
            reference = providers.adapter().submit_claim(claim.pk)
            referred_at = timezone.now()
        else:
            raise providers.provider_unavailable()
        if appeal:
            ClaimAppealReferral.objects.create(
                appeal=claim.appeal,
                external_reference=reference,
                referred_at=referred_at,
                **document,
            )
            new_status = ClaimStatus.APPEAL_REFERRED
        else:
            ClaimReferral.objects.create(
                claim=claim,
                partner=partner,
                external_reference=reference,
                referred_at=referred_at,
                **document,
            )
            new_status = ClaimStatus.REFERRED
        record_admin_action(
            request, "insurance.claim.refer", "ProtectionClaim", claim.pk, fields["reason"]
        )
        return _update(claim, new_status)

    return _execute(
        actor,
        "claim.refer",
        key,
        {**fields, "claim_id": claim_id, "expected": expected},
        queryset,
        apply,
    )


def decide_claim(request, claim_id, key, expected, fields):
    actor = request.user
    queryset = staff_claims(actor, MANAGE).filter(pk=claim_id)
    get_object_or_404(queryset)

    def apply():
        claim = get_object_or_404(
            queryset.select_for_update(of=("self",)).select_related(
                "coverage__policy__partner", "coverage__order"
            )
        )
        _expected(claim.version, expected)
        if claim.status not in (ClaimStatus.REFERRED, ClaimStatus.APPEAL_REFERRED):
            raise transition_error()
        appeal = claim.status == ClaimStatus.APPEAL_REFERRED
        if appeal and claim.decisions.filter(sequence=1, confirmed_by=actor).exists():
            raise DomainError(
                "FORBIDDEN_SCOPE", "Апелляцию подтверждает другой сотрудник.", status_code=403
            )
        decided = fields["decided_at"]
        earliest = claim.referral.referred_at
        if appeal:
            earliest = claim.appeal.claimappealreferral.referred_at
        if not earliest <= decided <= timezone.now():
            raise DomainError("BAD_REQUEST", "Недопустимая дата решения.")
        document = _document(
            actor,
            claim.coverage.order,
            fields["evidence_id"],
            synthetic=claim.coverage.policy.partner.synthetic,
            complaint_id=claim.complaint_id,
        )
        InsurerDecision.objects.create(
            claim=claim,
            sequence=2 if appeal else 1,
            approved=fields["approved"],
            reason=fields["reason"],
            decision_reference=fields["decision_reference"],
            decided_at=decided,
            **document,
        )
        record_admin_action(
            request, "insurance.claim.decision", "ProtectionClaim", claim.pk, fields["reason"]
        )
        return _update(claim, ClaimStatus.APPROVED if fields["approved"] else ClaimStatus.REJECTED)

    return _execute(
        actor,
        "claim.decision",
        key,
        {**fields, "claim_id": claim_id, "expected": expected},
        queryset,
        apply,
    )


def record_payout(request, claim_id, key, expected, fields):
    actor = request.user
    queryset = staff_claims(actor, PAYOUT).filter(pk=claim_id)
    get_object_or_404(queryset)

    def apply():
        claim = get_object_or_404(
            queryset.select_for_update(of=("self",)).select_related(
                "coverage__policy__product", "coverage__policy__partner", "coverage__order"
            )
        )
        _expected(claim.version, expected)
        if claim.status != ClaimStatus.APPROVED:
            raise transition_error()
        decision = claim.decisions.filter(approved=True).get()
        partner = claim.coverage.policy.partner
        limit = claim.coverage.policy.product.limit_minor
        if not decision.decided_at <= fields["paid_at"] <= timezone.now() or (
            limit is not None and fields["amount_minor"] > limit
        ):
            raise DomainError("BAD_REQUEST", "Сумма или дата выплаты не соответствует условиям.")
        document = _document(
            actor,
            claim.coverage.order,
            fields["evidence_id"],
            synthetic=partner.synthetic,
            complaint_id=claim.complaint_id,
        )
        ExternalPayoutReference.objects.create(
            claim=claim,
            incident=claim.incident,
            partner=partner,
            external_reference=fields["external_reference"],
            amount_minor=fields["amount_minor"],
            paid_at=fields["paid_at"],
            **document,
        )
        record_admin_action(
            request, "insurance.payout.record", "ProtectionClaim", claim.pk, fields["reason"]
        )
        return _update(claim, ClaimStatus.PAID)

    return _execute(
        actor,
        "claim.payout",
        key,
        {**fields, "claim_id": claim_id, "expected": expected},
        queryset,
        apply,
    )
