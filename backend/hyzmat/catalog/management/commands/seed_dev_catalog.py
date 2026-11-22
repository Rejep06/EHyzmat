from django.conf import settings
from django.core.management import BaseCommand, CommandError
from django.db import transaction

from hyzmat.catalog.models import (
    AssignmentMode,
    Category,
    CategoryGroup,
    CategoryRequirement,
    CategoryWorkflowConfig,
    PricingModel,
    RequirementKind,
    Workflow,
)
from hyzmat.geo.models import City, Region, RegionKind

GROUPS = (
    ("transport", "Транспорт", "Ulag", Workflow.TAXI, (("taxi", "Такси", "Taksi"),)),
    (
        "delivery",
        "Доставка",
        "Eltip bermek",
        Workflow.DELIVERY,
        (("courier", "Курьер", "Kurýer"),),
    ),
    (
        "home-services",
        "Бытовые услуги",
        "Öý hyzmatlary",
        Workflow.HOME_SERVICE,
        (
            ("plumbing", "Сантехника", "Santehnika"),
            ("electrical", "Электрика", "Elektrik"),
            ("cleaning", "Клининг", "Arassaçylyk"),
        ),
    ),
    (
        "beauty",
        "Красота и услуги по записи",
        "Gözellik hyzmatlary",
        Workflow.APPOINTMENT,
        (
            ("hairdresser", "Парикмахер", "Saç ussasy"),
            ("barber", "Барбер", "Barber"),
            ("manicure", "Маникюр", "Manikýur"),
            ("makeup", "Визажист", "Wizažist"),
        ),
    ),
)

PLANNED_MODES = {
    Workflow.TAXI: (
        AssignmentMode.FIRST_AVAILABLE,
        AssignmentMode.BIDDING,
        AssignmentMode.DIRECT,
    ),
    Workflow.DELIVERY: (AssignmentMode.FIRST_AVAILABLE, AssignmentMode.DIRECT),
    Workflow.HOME_SERVICE: (AssignmentMode.DIRECT, AssignmentMode.FIRST_AVAILABLE),
    Workflow.APPOINTMENT: (AssignmentMode.DIRECT,),
}


class Command(BaseCommand):
    help = "Add development catalog fixtures as unlaunched territories and draft categories."

    @transaction.atomic
    def handle(self, *args, **options):
        if settings.ENVIRONMENT not in {"development", "test"}:
            raise CommandError("Catalog fixtures are restricted to development and test.")

        for area, names, kind, city, city_names in (
            (
                "ashgabat",
                ("Ашхабад", "Aşgabat"),
                RegionKind.INDEPENDENT_CITY,
                "ashgabat",
                ("Ашхабад", "Aşgabat"),
            ),
            (
                "lebap",
                ("Лебапский велаят", "Lebap welaýaty"),
                RegionKind.VELAYAT,
                "turkmenabat",
                ("Туркменабат", "Türkmenabat"),
            ),
        ):
            region, _ = Region.objects.get_or_create(
                code=area,
                defaults={"name_ru": names[0], "name_tk": names[1], "kind": kind},
            )
            City.objects.get_or_create(
                code=city,
                defaults={"name_ru": city_names[0], "name_tk": city_names[1], "region": region},
            )

        for group_code, group_ru, group_tk, workflow, entries in GROUPS:
            group, _ = CategoryGroup.objects.get_or_create(
                code=group_code,
                defaults={"name_ru": group_ru, "name_tk": group_tk, "is_published": True},
            )
            for code, name_ru, name_tk in entries:
                category, created = Category.objects.get_or_create(
                    code=code,
                    defaults={
                        "name_ru": name_ru,
                        "name_tk": name_tk,
                        "group": group,
                        "workflow": workflow,
                    },
                )
                if created:
                    self._add_draft_config(category, workflow)
                if (
                    code == "taxi"
                    and category.workflow == Workflow.TAXI
                    and not category.is_published
                ):
                    CategoryRequirement.objects.get_or_create(
                        category=category,
                        code="dev-vehicle-evidence",
                        version=1,
                        defaults={
                            "kind": RequirementKind.VEHICLE,
                            "name_ru": "Подтверждение автомобиля (тестовое)",
                            "name_tk": "Ulagyň tassyklamasy (synag)",
                        },
                    )
        self.stdout.write(
            self.style.SUCCESS("Draft catalog and unlaunched territory fixtures ready.")
        )

    def _add_draft_config(self, category, workflow):
        modes = PLANNED_MODES[workflow]
        prices = [PricingModel.FIXED]
        if workflow != Workflow.APPOINTMENT:
            prices.append(PricingModel.NEGOTIATED)
        if category.code in {"plumbing", "electrical"}:
            prices.append(PricingModel.DIAGNOSTIC_THEN_QUOTE)
        config = CategoryWorkflowConfig.objects.create(
            category=category,
            assignment_modes=list(modes),
            default_assignment_mode=modes[0],
            pricing_models=prices,
        )
        category.current_config = config
        category.save(update_fields=["current_config", "updated_at"])
