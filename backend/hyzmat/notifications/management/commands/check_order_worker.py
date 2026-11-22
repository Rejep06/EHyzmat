from django.core.management.base import BaseCommand, CommandError
from redis.exceptions import RedisError

from ...heartbeat import worker_heartbeat_is_fresh


class Command(BaseCommand):
    help = "Check for a successful worker loop in the last 30 seconds."

    def handle(self, *args, **options):
        try:
            fresh = worker_heartbeat_is_fresh()
        except (RedisError, OSError):
            raise CommandError("Worker heartbeat storage is unreachable.") from None
        if not fresh:
            raise CommandError("No recent success from the order worker.")
        self.stdout.write("Order worker heartbeat is fresh.")
