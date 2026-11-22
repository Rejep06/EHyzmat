from django.core.management import BaseCommand

from hyzmat.accounts.models import PhoneChangeRequest
from hyzmat.accounts.phone_change import send_phone_change_notice


class Command(BaseCommand):
    help = "Retry a bounded batch of pending phone change notices."

    def handle(self, *args, **options):
        pending = PhoneChangeRequest.objects.filter(
            completed_at__isnull=False, notice_sent_at__isnull=True
        ).order_by("completed_at", "pk")[:100]
        sent = sum(send_phone_change_notice(change) for change in pending)
        self.stdout.write(f"Notices sent: {sent}.")
