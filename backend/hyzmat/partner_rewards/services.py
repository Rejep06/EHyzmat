import json
from dataclasses import asdict, dataclass
from hashlib import sha256
from uuid import UUID

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db.models import Prefetch, Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import NotFound

from hyzmat.access_control.authorization import is_restricted, require_permission, scoped_queryset
from hyzmat.access_control.models import Role, RoleGrant
from hyzmat.audit.services import record_admin_action, record_event
from hyzmat.catalog.models import Category
from hyzmat.core.errors import DomainError
from hyzmat.geo.http import check_version
from hyzmat.orders.commands import lock_order
from hyzmat.orders.models import OrderStatus
from hyzmat.reputation.reviews import final_executor_id

from .commands import conflict, execute
from .models import (
    MAX_BASIS_POINTS,
    CategoryAllocationWeight,
    CategoryRevenueAllocation,
    ReportedServicePayment,
    RevenueAllocationRuleVersion,
    RevenueCalculation,
    RewardAccrual,
    SettlementLine,
    SettlementStatement,
)

RULES_MANAGE = "rewards.rules.manage"
ACCRUALS_MANAGE = "rewards.accruals.manage"
ACCRUALS_READ = "rewards.accruals.read"
SETTLEMENTS_MANAGE = "rewards.settlements.manage"
REPORTS_READ = "finance.reports.read"
OWNER = (Role.SUPER_ADMIN,)
FINANCE = (Role.SUPER_ADMIN, Role.FINANCE_VIEWER)
REPORT_ROLES = (*FINANCE, Role.REGIONAL_MANAGER, Role.CATEGORY_MANAGER)


def require_owner(actor, action):
    require_permission(actor, action, roles=OWNER)


def rule_rows():
    return RevenueAllocationRuleVersion.objects.prefetch_related("weights")


def create_rule(request, key, *, weights, effective_at, terms_reference, reason):
    require_owner(request.user, RULES_MANAGE)
    weights = sorted(weights, key=lambda item: item["category_id"])

    def apply():
        if effective_at <= timezone.now():
            raise DomainError("BAD_REQUEST", "Начало действия должно быть в будущем.")
        categories = {item["category_id"] for item in weights}
        if len(categories) != len(weights) or Category.objects.filter(
            pk__in=categories
        ).count() != len(categories):
            raise DomainError("BAD_REQUEST", "Укажите существующие категории без повторов.")
        if not weights or sum(item["revenue_weight_bps"] for item in weights) > MAX_BASIS_POINTS:
            raise DomainError("BAD_REQUEST", "Сумма долей должна быть больше нуля и не выше 100%.")
        rule = RevenueAllocationRuleVersion.objects.create(
            effective_at=effective_at, terms_reference=terms_reference, created_by=request.user
        )
        CategoryAllocationWeight.objects.bulk_create(
            CategoryAllocationWeight(rule=rule, **item) for item in weights
        )
        record_admin_action(
            request, "rewards.rule.draft", "RevenueAllocationRuleVersion", rule.pk, reason
        )
        return rule

    payload = {
        "weights": weights,
        "effective_at": effective_at,
        "terms_reference": terms_reference,
        "reason": reason,
    }
    return execute(request.user, "create_rule", key, payload, apply)


def approve_rule(request, rule_id, key, reason):
    require_owner(request.user, RULES_MANAGE)

    def apply():
        rule = get_object_or_404(
            RevenueAllocationRuleVersion.objects.select_for_update(), pk=rule_id
        )
        check_version(request, rule.version)
        now = timezone.now()
        if rule.approved_at or rule.effective_at <= now:
            raise conflict("Версия уже утверждена или дата начала прошла.")
        if RevenueAllocationRuleVersion.objects.filter(
            effective_at=rule.effective_at, approved_at__isnull=False
        ).exists():
            raise conflict("На это время уже утверждена другая версия.")
        rule.approved_at = now
        rule.approved_by = request.user
        rule.save(update_fields=("approved_at", "approved_by"))
        record_admin_action(
            request, "rewards.rule.approve", "RevenueAllocationRuleVersion", rule.pk, reason
        )
        return rule

    payload = {"rule_id": rule_id, "if_match": request.headers.get("If-Match"), "reason": reason}
    return execute(request.user, "approve_rule", key, payload, apply)


def _manager_grants(categories, at):
    rows = (
        RoleGrant.objects.filter(
            role=Role.CATEGORY_MANAGER,
            scope__region_id__isnull=True,
            scope__category_id__in=categories,
            starts_at__lte=at,
        )
        .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=at))
        .filter(Q(revoked_at__isnull=True) | Q(revoked_at__gt=at))
        .select_related("scope")
    )
    grants = {}
    for row in rows:
        if row.scope.category_id in grants:
            raise conflict("На момент поступления обнаружены пересекающиеся назначения.")
        grants[row.scope.category_id] = row
    return grants


def _share(value, bps):
    return value * bps // MAX_BASIS_POINTS


@dataclass(frozen=True)
class CalculationLine:
    category_id: UUID
    weight_bps: int
    reward_rate_bps: int
    amount_minor: int
    manager_grant_id: UUID | None
    manager_id: UUID | None
    reward_minor: int


@dataclass(frozen=True)
class Calculation:
    payment: object
    refund: object | None
    original: RevenueCalculation | None
    rule: RevenueAllocationRuleVersion
    net_before_minor: int
    net_after_minor: int
    lines: tuple[CalculationLine, ...]

    @property
    def occurred_at(self):
        return self.refund.confirmed_at if self.refund is not None else self.payment.confirmed_at

    @property
    def payment_id(self):
        return self.payment.pk

    @property
    def refund_id(self):
        return self.refund.pk if self.refund else None

    @property
    def rule_id(self):
        return self.rule.pk

    @property
    def is_test(self):
        return self.payment.is_test

    @property
    def preview_hash(self):
        input_snapshot = {
            "payment_id": self.payment_id,
            "refund_id": self.refund_id,
            "rule_id": self.rule_id,
            "net_before_minor": self.net_before_minor,
            "net_after_minor": self.net_after_minor,
            "lines": [asdict(row) for row in self.lines],
        }
        encoded = json.dumps(input_snapshot, cls=DjangoJSONEncoder, sort_keys=True).encode()
        return sha256(encoded).hexdigest()


def calculation_rows():
    return RevenueCalculation.objects.prefetch_related(
        Prefetch(
            "allocations",
            queryset=CategoryRevenueAllocation.objects.select_related(
                "manager_grant", "reward"
            ).order_by("category_id"),
        )
    )


def _calculate(payment_id, refund_id=None, *, lock=False):
    from hyzmat.payments.models import PaymentRefund, PaymentTransaction

    query = PaymentTransaction.objects.all()
    if settings.ENVIRONMENT == "production":
        query = query.filter(is_test=False)
    if lock:
        query = query.select_for_update(no_key=True)
    payment = get_object_or_404(query, pk=payment_id)
    net = payment.amount_minor - payment.fee_minor - payment.insurance_transit_minor
    if not 0 <= net <= payment.amount_minor or payment.currency != "TMT":
        raise conflict("Суммы подтверждённой записи расходятся.")
    original = RevenueCalculation.objects.filter(payment=payment, original__isnull=True).first()
    if refund_id is None:
        if original is not None:
            raise conflict("Поступление уже распределено.")
        rule = (
            rule_rows()
            .filter(approved_at__isnull=False, effective_at__lte=payment.confirmed_at)
            .order_by("-effective_at")
            .first()
        )
        if rule is None:
            raise conflict("На дату поступления отсутствует утверждённое правило.")
        weights = list(rule.weights.order_by("category_id"))
        grants = _manager_grants([row.category_id for row in weights], payment.confirmed_at)
        lines = tuple(_initial_line(row, net, grants.get(row.category_id)) for row in weights)
        return Calculation(payment, None, None, rule, 0, net, lines)

    refund = get_object_or_404(PaymentRefund, pk=refund_id, payment=payment)
    if original is None:
        raise conflict("Сначала зафиксируйте исходное распределение.")
    if RevenueCalculation.objects.filter(refund=refund).exists():
        raise conflict("Возврат уже отражён в расчёте.")
    if (
        refund.is_test != payment.is_test
        or refund.currency != payment.currency
        or refund.confirmed_at < payment.confirmed_at
    ):
        raise conflict("Возврат расходится с исходной записью.")
    previously_refunded = (
        original.adjustments.aggregate(total=Sum("refund_amount_minor"))["total"] or 0
    )
    before = max(0, original.net_after_minor - previously_refunded)
    after = max(0, before - refund.amount_minor)
    lines = tuple(
        _adjustment_line(row, before, after)
        for row in original.allocations.select_related("manager_grant").order_by("category_id")
    )
    return Calculation(payment, refund, original, original.rule, before, after, lines)


def _initial_line(row, net, grant):
    amount = _share(net, row.revenue_weight_bps)
    return CalculationLine(
        row.category_id,
        row.revenue_weight_bps,
        row.reward_rate_bps,
        amount,
        grant.pk if grant else None,
        grant.user_id if grant else None,
        _share(amount, row.reward_rate_bps) if grant else 0,
    )


def _adjustment_line(row, before, after):
    previous = _share(before, row.weight_bps)
    remaining = _share(after, row.weight_bps)
    grant = row.manager_grant
    return CalculationLine(
        row.category_id,
        row.weight_bps,
        row.reward_rate_bps,
        remaining - previous,
        grant.pk if grant else None,
        grant.user_id if grant else None,
        _share(remaining, row.reward_rate_bps) - _share(previous, row.reward_rate_bps)
        if grant
        else 0,
    )


def preview(request, *, payment_id, refund_id=None):
    require_owner(request.user, ACCRUALS_MANAGE)
    return _calculate(payment_id, refund_id)


def post_calculation(request, key, *, payment_id, rule_id, preview_hash, reason, refund_id=None):
    require_owner(request.user, ACCRUALS_MANAGE)

    def apply():
        snapshot = _calculate(payment_id, refund_id, lock=True)
        if snapshot.rule_id != rule_id or snapshot.preview_hash != preview_hash:
            raise DomainError(
                "STALE_VERSION",
                "Расчёт изменился. Выполните предварительный расчёт.",
                status_code=412,
            )
        calculation = RevenueCalculation.objects.create(
            rule=snapshot.rule,
            payment=snapshot.payment,
            refund=snapshot.refund,
            original=snapshot.original,
            occurred_at=snapshot.occurred_at,
            net_before_minor=snapshot.net_before_minor,
            net_after_minor=snapshot.net_after_minor,
            refund_amount_minor=snapshot.refund.amount_minor if snapshot.refund else 0,
            is_test=snapshot.is_test,
            created_by=request.user,
        )
        for line in snapshot.lines:
            allocation = CategoryRevenueAllocation.objects.create(
                calculation=calculation,
                category_id=line.category_id,
                manager_grant_id=line.manager_grant_id,
                amount_minor=line.amount_minor,
                weight_bps=line.weight_bps,
                reward_rate_bps=line.reward_rate_bps,
            )
            if line.reward_minor:
                RewardAccrual.objects.create(
                    allocation=allocation,
                    manager_id=line.manager_id,
                    manager_grant_id=line.manager_grant_id,
                    amount_minor=line.reward_minor,
                )
        record_admin_action(
            request, "rewards.calculation.post", "RevenueCalculation", calculation.pk, reason
        )
        return calculation

    return execute(
        request.user,
        "post_calculation",
        key,
        {
            "payment_id": payment_id,
            "rule_id": rule_id,
            "refund_id": refund_id,
            "preview_hash": preview_hash,
            "reason": reason,
        },
        apply,
    )


def accrual_rows(actor, *, is_test=False):
    rows = RewardAccrual.objects.filter(allocation__calculation__is_test=is_test)
    finance = scoped_queryset(
        rows,
        actor,
        ACCRUALS_READ,
        category_field="allocation__category_id",
        roles=FINANCE,
    )
    own = scoped_queryset(
        rows.filter(manager=actor),
        actor,
        ACCRUALS_READ,
        category_field="allocation__category_id",
        roles=(Role.CATEGORY_MANAGER,),
    )
    return (finance | own).select_related("allocation__calculation")


def allow_test_reporting(is_test):
    if is_test and settings.ENVIRONMENT == "production":
        raise DomainError("FORBIDDEN_SCOPE", "Тестовые записи недоступны.", status_code=403)


def record_settlement(
    request,
    key,
    *,
    accrual_ids,
    external_reference,
    document_reference,
    confirmed_at,
    amount_minor,
    reason,
):
    require_owner(request.user, SETTLEMENTS_MANAGE)
    accrual_ids = sorted(set(accrual_ids))

    def apply():
        rows = list(
            RewardAccrual.objects.select_for_update(of=("self",))
            .filter(pk__in=accrual_ids)
            .select_related("allocation__calculation")
            .order_by("pk")
        )
        if len(rows) != len(accrual_ids) or not rows:
            raise NotFound()
        first = rows[0]
        category_id = first.allocation.category_id
        is_test = first.allocation.calculation.is_test
        allow_test_reporting(is_test)
        if confirmed_at > timezone.now() or any(
            row.allocation.calculation.occurred_at > confirmed_at for row in rows
        ):
            raise DomainError("BAD_REQUEST", "Дата подтверждения не соответствует начислениям.")
        if any(
            row.manager_id != first.manager_id
            or row.allocation.category_id != category_id
            or row.allocation.calculation.is_test != is_test
            for row in rows
        ):
            raise DomainError("BAD_REQUEST", "Укажите начисления одной категории и управляющего.")
        if (
            SettlementLine.objects.filter(accrual_id__in=accrual_ids).exists()
            or SettlementStatement.objects.filter(
                is_test=is_test, external_reference=external_reference
            ).exists()
        ):
            raise conflict("Ссылка или начисление уже зарегистрированы.")
        if sum(row.amount_minor for row in rows) != amount_minor or amount_minor <= 0:
            raise DomainError("BAD_REQUEST", "Сумма не равна итоговой сумме начислений.")
        statement = SettlementStatement.objects.create(
            manager_id=first.manager_id,
            category_id=category_id,
            external_reference=external_reference,
            document_reference=document_reference,
            confirmed_at=confirmed_at,
            amount_minor=amount_minor,
            is_test=is_test,
            recorded_by=request.user,
        )
        SettlementLine.objects.bulk_create(
            SettlementLine(statement=statement, accrual=row) for row in rows
        )
        record_admin_action(
            request, "rewards.settlement.record", "SettlementStatement", statement.pk, reason
        )
        return statement

    return execute(
        request.user,
        "record_settlement",
        key,
        {
            "accrual_ids": accrual_ids,
            "external_reference": external_reference,
            "document_reference": document_reference,
            "confirmed_at": confirmed_at,
            "amount_minor": amount_minor,
            "reason": reason,
        },
        apply,
    )


def service_payment(request, order_id, key, amount_minor, expected_version):
    def apply():
        order = lock_order(order_id)
        if final_executor_id(order) != request.user.pk:
            raise NotFound()
        if is_restricted(
            request.user,
            "orders.service_payment.report",
            region_id=order.city.region_id,
            category_id=order.category_id,
        ):
            raise DomainError("FORBIDDEN_SCOPE", "Действие ограничено.", status_code=403)
        check_version(request, order.status_version)
        if order.status != OrderStatus.COMPLETED:
            raise conflict("Заказ ещё не завершён.")
        if ReportedServicePayment.objects.filter(order=order).exists():
            raise conflict("Исполнитель уже сообщил об оплате.")
        row = ReportedServicePayment.objects.create(
            order=order,
            reported_by=request.user,
            amount_minor=amount_minor,
        )
        record_event(
            "orders.service_payment.reported", "ReportedServicePayment", row.pk, actor=request.user
        )
        return row

    return execute(
        request.user,
        "service_payment",
        key,
        {
            "order_id": order_id,
            "amount_minor": amount_minor,
            "order_version": expected_version,
        },
        apply,
    )
