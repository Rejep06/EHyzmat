from django.conf import settings
from django.core.management import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from ...models import Attachment


class Command(BaseCommand):
    help = "Delete one bounded batch of expired, unused development photo uploads."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=200)

    @transaction.atomic
    def handle(self, *args, **options):
        limit = options["limit"]
        if not 1 <= limit <= 1000:
            raise CommandError("--limit must be between 1 and 1000.")
        if settings.ENVIRONMENT not in {"development", "test"}:
            raise CommandError("This command is for development and test environments.")
        ids = list(
            Attachment.objects.select_for_update(skip_locked=True)
            .filter(expires_at__lte=timezone.now(), order__isnull=True, message__isnull=True)
            .order_by("expires_at", "pk")
            .values_list("pk", flat=True)[:limit]
        )
        count, _ = Attachment.objects.filter(pk__in=ids).delete()
        self.stdout.write(f"Deleted {count} expired unused photos.")
