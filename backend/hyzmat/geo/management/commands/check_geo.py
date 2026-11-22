import json
from pathlib import Path

from django.conf import settings
from django.core.management import BaseCommand, CommandError

from hyzmat.geo.providers import Coordinate, GeoFailure, OSRMClient, number


class Command(BaseCommand):
    help = "Check operator-reviewed road cases against OSRM; not a field survey substitute."

    def add_arguments(self, parser):
        parser.add_argument("cases", type=Path, help="JSON list of reviewed route cases.")

    def handle(self, *args, **options):
        if settings.HYZMAT_ROUTING_BACKEND != "osrm":
            raise CommandError("Routing is not configured.")
        try:
            cases = json.loads(options["cases"].read_text())
            if not isinstance(cases, list) or not 1 <= len(cases) <= 200:
                raise ValueError("Expected 1–200 independently reviewed route cases.")
        except (OSError, ValueError) as error:
            raise CommandError(str(error)) from None
        client = OSRMClient(
            settings.HYZMAT_OSRM_URL,
            timeout=settings.HYZMAT_GEO_TIMEOUT_SECONDS,
            snap_radius_m=settings.HYZMAT_ROUTING_SNAP_RADIUS_M,
        )
        failed = 0
        for case in cases:
            output = {"passed": False, "dataset_version": settings.HYZMAT_ROUTING_DATASET_VERSION}
            try:
                if not isinstance(case, dict):
                    raise ValueError("Case must be an object.")
                output["name"] = case["name"]
                if not isinstance(case["name"], str) or not 1 <= len(case["name"]) <= 120:
                    raise ValueError("Case needs a short name.")
                expected = case.get("expected", "route")
                if expected not in {"route", "no_route"}:
                    raise ValueError("Expected must be route or no_route.")
                if expected == "route":
                    low = number(case["min_distance_m"], minimum=0, maximum=5_000_000)
                    high = number(case["max_distance_m"], minimum=low, maximum=5_000_000)
                origin = Coordinate(**case["origin"])
                destination = Coordinate(**case["destination"])
                try:
                    result = client.route(origin, destination)
                except GeoFailure as error:
                    output["passed"] = expected == "no_route" and error.code == "ROUTE_NOT_FOUND"
                    output["error"] = error.code
                else:
                    meters = result["distance_m"]
                    output.update({
                        "passed": expected == "route" and low <= meters <= high,
                        "distance_m": meters,
                        "duration_seconds": result["duration_seconds"],
                    })
            except (KeyError, ValueError, TypeError):
                output["error"] = "INVALID_CASE: supply reviewed coordinates and distance bounds"
            failed += not output["passed"]
            self.stdout.write(json.dumps(output, ensure_ascii=False))
        if failed:
            raise CommandError(f"{failed} cases failed. Do not promote this graph.")
        self.stdout.write("Configured cases passed. Actual road access still requires field review.")
