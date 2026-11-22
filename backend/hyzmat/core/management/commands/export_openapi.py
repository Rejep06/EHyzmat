from io import StringIO
from pathlib import Path

from django.core.management import BaseCommand, CommandError, call_command

CONTRACT_PATH = Path(__file__).resolve().parents[5] / "contracts" / "openapi.yaml"


class Command(BaseCommand):
    help = "Export or verify the committed OpenAPI contract."

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true")

    def handle(self, *args, **options):
        buffer = StringIO()
        call_command("spectacular", validate=True, fail_on_warn=True, stdout=buffer)
        schema = buffer.getvalue()
        if options["check"]:
            if not CONTRACT_PATH.exists() or CONTRACT_PATH.read_text(encoding="utf-8") != schema:
                raise CommandError(
                    "OpenAPI contract is stale. Run python manage.py export_openapi."
                )
            self.stdout.write(self.style.SUCCESS("OpenAPI contract is valid and current."))
            return
        CONTRACT_PATH.write_text(schema, encoding="utf-8")
        self.stdout.write(self.style.SUCCESS("Updated contracts/openapi.yaml."))
