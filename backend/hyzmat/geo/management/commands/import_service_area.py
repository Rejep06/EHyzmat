import json
from pathlib import Path

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.management import BaseCommand, CommandError
from django.core.validators import validate_slug
from django.db import transaction
from rest_framework.exceptions import ValidationError

from hyzmat.geo.models import City, ServiceArea
from hyzmat.geo.providers import TM_BBOX
from hyzmat.geo.serializers import GeoJsonBoundary


class Command(BaseCommand):
    help = ("Validate a reviewed WGS84 Polygon/MultiPolygon and "
            "optionally create a NEW inactive service area.")

    def add_arguments(self, parser):
        parser.add_argument("file", type=Path)
        parser.add_argument("--city", required=True, help="Existing city code.")
        parser.add_argument("--code", required=True)
        parser.add_argument("--name-ru", required=True)
        parser.add_argument("--name-tk", required=True)
        parser.add_argument("--source", required=True, help="Actual source/review reference, not a fabricated approval.")
        parser.add_argument("--apply", action="store_true", help="Without this flag, validation only.")

    @transaction.atomic
    def handle(self, *args, **options):
        try:
            path = options["file"]
            if path.stat().st_size > 1_000_000:
                raise ValueError("GeoJSON exceeds 1 MB.")
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("type") == "Feature":
                data = data["geometry"]
            if data.get("type") == "Polygon":
                data = {"type": "MultiPolygon", "coordinates": [data["coordinates"]]}
            boundary = GeoJsonBoundary().run_validation(data)
            west, south, east, north = TM_BBOX
            a, b, c, d = boundary.extent
            if not (west <= a <= c <= east and south <= b <= d <= north):
                raise ValueError("Boundary outside coarse Turkmenistan bounding box; check lon/lat order.")
            validate_slug(options["code"])
            if not 1 <= len(options["code"]) <= 64:
                raise ValueError("Area code exceeds 64 characters.")
            for key, limit in (("source", 240), ("name_ru", 120), ("name_tk", 120)):
                if not 1 <= len(options[key].strip()) <= limit:
                    raise ValueError(f"Invalid {key} length.")
            city = City.objects.get(code=options["city"])
            if ServiceArea.objects.filter(city=city, code=options["code"]).exists():
                raise ValueError("Area already exists; use versioned Admin editing. Nothing overwritten.")
        except (OSError, ValueError, KeyError, AttributeError, TypeError, ValidationError, DjangoValidationError, City.DoesNotExist) as error:
            raise CommandError(str(error)) from None
        if not options["apply"]:
            self.stdout.write("VALID: no changes made. Re-run with --apply after source review.")
            return
        area = ServiceArea.objects.create(city=city, code=options["code"], boundary=boundary,
            name_ru=options["name_ru"].strip(), name_tk=options["name_tk"].strip(),
            source_reference=options["source"].strip(), is_active=False)
        self.stdout.write(f"Created INACTIVE service area {area.pk}. Activation requires Admin review.")
