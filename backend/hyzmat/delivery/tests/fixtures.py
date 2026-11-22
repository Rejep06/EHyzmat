from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.utils import timezone

from hyzmat.catalog.models import (
    AssignmentMode,
    Category,
    CategoryAvailability,
    CategoryGroup,
    CategoryWorkflowConfig,
    PricingModel,
    Workflow,
)
from hyzmat.delivery.policy_models import DeliveryPolicy
from hyzmat.executors.models import (
    AvailabilitySession,
    ExecutorProfile,
    ExecutorService,
    VerificationCase,
    VerificationKind,
    VerificationState,
)
from hyzmat.geo.models import City, Region, RegionKind
from hyzmat.orders import commands
from hyzmat.orders.models import Order


def arrived_delivery():
    users = get_user_model().objects
    sender = users.create_user("+99366123456")
    courier = users.create_user("+99367123456")
    other = users.create_user("+99368123456")
    region = Region.objects.create(
        code="delivery-proof-region",
        kind=RegionKind.VELAYAT,
        name_ru="Регион",
        name_tk="Welaýat",
        is_launched=True,
        source_reference="Test fixture",
    )
    city = City.objects.create(
        region=region,
        code="delivery-proof-city",
        name_ru="Город",
        name_tk="Şäher",
        is_launched=True,
        source_reference="Test fixture",
    )
    group = CategoryGroup.objects.create(
        code="delivery-proof-group",
        name_ru="Курьеры",
        name_tk="Eltip bermek",
        is_published=True,
    )
    category = Category.objects.create(
        group=group,
        code="delivery-proof",
        name_ru="Доставка",
        name_tk="Eltip bermek",
        workflow=Workflow.DELIVERY,
        is_published=True,
    )
    category.current_config = CategoryWorkflowConfig.objects.create(
        category=category,
        assignment_modes=[AssignmentMode.DIRECT],
        default_assignment_mode=AssignmentMode.DIRECT,
        pricing_models=[PricingModel.FIXED],
    )
    category.save(update_fields=["current_config"])
    CategoryAvailability.objects.create(category=category, region=region, is_enabled=True)
    DeliveryPolicy.objects.create(
        category=category,
        version=1,
        allowed_content_codes=["test-parcel"],
        max_weight_grams=5000,
        max_length_cm=50,
        max_width_cm=50,
        max_height_cm=50,
        max_declared_value_minor=100_000,
        legal_reference="Isolated test fixture",
        created_by=other,
        approved_by=sender,
        approved_at=timezone.now(),
        approval_key=uuid4(),
        approval_reason="Isolated test fixture",
        approval_category_version=category.version,
    )
    profile = approved_courier(courier, category, city)
    return place_arrived_delivery(sender, profile, category, city), sender, courier, other


def approved_courier(courier, category, city):
    profile = ExecutorProfile.objects.create(user=courier, display_name="Курьер", home_city=city)
    profile.identity_approved_case = VerificationCase.objects.create(
        profile=profile,
        region=city.region,
        kind=VerificationKind.IDENTITY,
        state=VerificationState.APPROVED,
    )
    profile.save(update_fields=["identity_approved_case"])
    service = ExecutorService.objects.create(
        profile=profile,
        category=category,
        city=city,
        pricing_model=PricingModel.FIXED,
        is_active=True,
    )
    service.approved_case = VerificationCase.objects.create(
        profile=profile,
        region=city.region,
        category=category,
        service=service,
        kind=VerificationKind.CATEGORY,
        state=VerificationState.APPROVED,
    )
    service.save(update_fields=["approved_case"])
    now = timezone.now()
    AvailabilitySession.objects.create(
        service=service, starts_at=now, expires_at=now + timedelta(minutes=30)
    )
    return profile


def place_arrived_delivery(sender, profile, category, city, *, key_prefix="delivery"):
    courier = profile.user
    draft = commands.create(
        actor=sender,
        idempotency_key=f"create-{key_prefix}",
        category_id=category.pk,
        city_id=city.pk,
        workflow=Workflow.DELIVERY,
        pricing_model=PricingModel.FIXED,
        assignment_mode=AssignmentMode.DIRECT,
        detail={
            "pickup": {"address": "Точка получения"},
            "dropoff": {"address": "Точка вручения"},
            "sender": {"phone": sender.phone},
            "recipient": {"phone": "+99365123456"},
            "recipient_contact_acknowledged": True,
            "parcel": {
                "content_code": "test-parcel",
                "description": "Коробка",
                "weight_grams": 500,
                "length_cm": 20,
                "width_cm": 15,
                "height_cm": 10,
            },
        },
        terms={"amount_minor": 1800, "payer": "SENDER"},
    )
    order_id = draft.order_id
    commands.publish(
        order_id,
        actor=sender,
        expected_version=draft.status_version,
        idempotency_key=f"publish-{key_prefix}",
        executor_profile_id=profile.pk,
    )
    published = Order.objects.get(pk=order_id)
    accepted = commands.accept_order(
        order_id,
        actor=courier,
        expected_version=published.status_version,
        idempotency_key=f"accept-{key_prefix}",
        search_round=published.search_round,
        agreement_version=published.pending_agreement_version,
    )
    en_route = commands.en_route(
        order_id,
        actor=courier,
        expected_version=accepted.status_version,
        idempotency_key=f"en-route-{key_prefix}",
    )
    commands.arrive(
        order_id,
        actor=courier,
        expected_version=en_route.status_version,
        idempotency_key=f"arrive-{key_prefix}",
    )
    return Order.objects.get(pk=order_id)
