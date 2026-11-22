from django.core.management import BaseCommand, CommandError
from django.db import transaction

from hyzmat.geo.models import City, Region, RegionKind


class Command(BaseCommand):
    help = ("Idempotently prepare the two launch cities, without "
            "opening them or fabricating boundaries.")

    @transaction.atomic
    def handle(self, *args, **options):
        for code, name_ru, name_tk, region_code, region_ru, region_tk, kind in (
            ("ashgabat", "Ашхабад", "Aşgabat", "ashgabat", "Ашхабад", "Aşgabat", RegionKind.INDEPENDENT_CITY),
            ("turkmenabat", "Туркменабат", "Türkmenabat", "lebap", "Лебапский велаят", "Lebap welaýaty", RegionKind.VELAYAT),
        ):
            region, _ = Region.objects.get_or_create(code=region_code, defaults={
                "name_ru": region_ru, "name_tk": region_tk, "kind": kind,
            })
            city, created = City.objects.get_or_create(code=code, defaults={
                "name_ru": name_ru, "name_tk": name_tk, "region": region,
            })
            if region.kind != kind or city.region_id != region.pk:
                raise CommandError("Existing geography conflicts with the launch city definition; review manually.")
            self.stdout.write(f"{code}: {city.pk}; {'created as draft' if created else 'preserved'}")
        self.stdout.write(("No territory was launched; approve sources, coverage "
             "and category availability in Admin."))
