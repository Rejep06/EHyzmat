from django.db import connection
from django.db.models import BigIntegerField, Case, Count, F, OuterRef, Subquery, Sum, When
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast, Coalesce

from hyzmat.access_control.authorization import require_permission, scoped_queryset
from hyzmat.appointments.booking_models import BookingRevision
from hyzmat.catalog.models import Workflow
from hyzmat.delivery.models import DeliveryAgreement, DeliveryOutcome
from hyzmat.home_services.models import OrderAgreement
from hyzmat.orders.models import Order, OrderStatus
from hyzmat.taxi.models import TaxiAgreement

from .models import ReportedServicePayment
from .services import FINANCE, REPORT_ROLES, REPORTS_READ, allow_test_reporting


def _period(queryset, field, start_at, end_at):
    return queryset.filter(**{f"{field}__gte": start_at, f"{field}__lt": end_at})


def _agreement(model, field="amount_minor"):
    return Subquery(
        model.objects.filter(order_id=OuterRef("pk"), version=OuterRef("active_agreement_version"))
        .order_by()
        .values(field)[:1],
        output_field=BigIntegerField(),
    )


def _service_activity(actor, start_at, end_at, region_id, category_id):
    scope = {}
    if region_id:
        scope["city__region_id"] = region_id
    if category_id:
        scope["category_id"] = category_id
    orders = scoped_queryset(
        Order.objects.filter(**scope),
        actor,
        REPORTS_READ,
        region_field="city__region_id",
        category_field="category_id",
        roles=REPORT_ROLES,
    )
    # Appointment prices come from the immutable booking revision, never the mutable service price.
    booking_price = (
        BookingRevision.objects.filter(
            booking_id=OuterRef("appointment__pk"), superseded_at__isnull=True
        )
        .annotate(
            quoted_price=Cast(KeyTextTransform("amount_minor", "snapshot"), BigIntegerField())
        )
        .order_by()
        .values("quoted_price")[:1]
    )
    quoted_amount = Case(
        When(workflow=Workflow.HOME_SERVICE, then=_agreement(OrderAgreement)),
        When(
            workflow=Workflow.TAXI,
            then=Coalesce(
                F("taxi__settled_amount_minor"),
                _agreement(TaxiAgreement),
                output_field=BigIntegerField(),
            ),
        ),
        When(
            workflow=Workflow.DELIVERY,
            delivery__outcome=DeliveryOutcome.RETURNED,
            then=_agreement(DeliveryAgreement, "return_amount_minor"),
        ),
        When(workflow=Workflow.DELIVERY, then=_agreement(DeliveryAgreement)),
        When(
            workflow=Workflow.APPOINTMENT,
            then=Subquery(booking_price, output_field=BigIntegerField()),
        ),
        output_field=BigIntegerField(),
    )
    completed = _period(orders, "updated_at", start_at, end_at).filter(status=OrderStatus.COMPLETED)
    metrics = completed.annotate(agreement_amount=quoted_amount).aggregate(
        completed_orders=Count("pk"),
        completed_orders_with_agreed_amount=Count("agreement_amount"),
        completed_order_agreed_amount_minor=Sum("agreement_amount"),
    )
    payments = _period(
        ReportedServicePayment.objects.filter(order__in=orders), "reported_at", start_at, end_at
    )
    return metrics | payments.aggregate(
        executor_reported_payments=Count("pk"),
        executor_reported_amount_minor=Sum("amount_minor"),
    )


def _platform_activity(start_at, end_at, is_test):
    # All cash and allocation aggregates use the same PostgreSQL statement snapshot.
    with connection.cursor() as cursor:
        cursor.execute(
            """
            WITH period AS (
                SELECT %s::timestamptz AS start_at, %s::timestamptz AS end_at, %s::bool AS is_test
            ),
            receipts AS (
                SELECT COALESCE(sum(p.amount_minor), 0) AS receipts_minor,
                       COALESCE(sum(p.fee_minor), 0) AS fees_minor,
                       COALESCE(sum(p.insurance_transit_minor), 0) AS insurance_transit_minor
                  FROM payments_paymenttransaction p, period t
                 WHERE p.is_test = t.is_test AND p.confirmed_at >= t.start_at
                   AND p.confirmed_at < t.end_at
            ),
            refunds AS (
                SELECT COALESCE(sum(r.amount_minor), 0) AS refunds_minor
                  FROM payments_paymentrefund r, period t
                 WHERE r.is_test = t.is_test AND r.confirmed_at >= t.start_at
                   AND r.confirmed_at < t.end_at
            ),
            allocations AS (
                SELECT COALESCE(sum(a.amount_minor), 0) AS allocated_minor,
                       COALESCE(sum(r.amount_minor), 0) AS manager_accruals_minor
                  FROM partner_rewards_categoryrevenueallocation a
                  JOIN partner_rewards_revenuecalculation c ON c.id = a.calculation_id
             LEFT JOIN partner_rewards_rewardaccrual r ON r.allocation_id = a.id
                 CROSS JOIN period t
                 WHERE c.is_test = t.is_test AND c.occurred_at >= t.start_at
                   AND c.occurred_at < t.end_at
            ),
            settlements AS (
                SELECT COALESCE(sum(s.amount_minor), 0) AS external_settlements_minor
                  FROM partner_rewards_settlementstatement s, period t
                 WHERE s.is_test = t.is_test AND s.confirmed_at >= t.start_at
                   AND s.confirmed_at < t.end_at
            )
            SELECT * FROM receipts CROSS JOIN refunds CROSS JOIN allocations CROSS JOIN settlements
            """,
            (start_at, end_at, is_test),
        )
        totals = dict(
            zip((column.name for column in cursor.description), cursor.fetchone(), strict=True)
        )
    net = (
        totals["receipts_minor"]
        - totals["refunds_minor"]
        - totals["fees_minor"]
        - totals["insurance_transit_minor"]
    )
    return totals | {
        "net_platform_revenue_minor": net,
        "unallocated_minor": net - totals["allocated_minor"],
    }


def financial_report(
    actor, *, start_at, end_at, region_id=None, category_id=None, synthetic_only=False
):
    global_scope = region_id is None and category_id is None
    roles = FINANCE if global_scope else REPORT_ROLES
    require_permission(
        actor, REPORTS_READ, region_id=region_id, category_id=category_id, roles=roles
    )
    allow_test_reporting(synthetic_only)
    return {
        "currency": "TMT",
        "start_at": start_at,
        "end_at": end_at,
        "region_id": region_id,
        "category_id": category_id,
        "synthetic_only": synthetic_only,
        "platform": _platform_activity(start_at, end_at, synthetic_only) if global_scope else None,
        "service_activity": None
        if synthetic_only
        else _service_activity(actor, start_at, end_at, region_id, category_id),
    }
