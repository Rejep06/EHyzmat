import json
import logging
import signal
from time import monotonic, sleep

from django.core.management import BaseCommand
from django.db import DatabaseError, close_old_connections
from redis.exceptions import RedisError

from ...events import publish_pending

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Advance product deadlines and deliver notifications."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        from hyzmat.appointments.booking import emit_due_reminders
        from hyzmat.billing.policy import advance_scheduled
        from hyzmat.calls.services import advance_calls
        from hyzmat.case_evidence.services import purge_case_evidence
        from hyzmat.jobs.moderation import prepare_application_exports
        from hyzmat.jobs.vacancies import expire_due
        from hyzmat.orders.commands import advance_searches, auto_close_due
        from hyzmat.payments.cards import purge_deleted_cards
        from hyzmat.payments.services import reconcile_pending
        from hyzmat.reputation.remedial import expire_due as expire_remedial_visits
        from hyzmat.taxi.offers import expire_offers
        from hyzmat.taxi.pricing import purge_unused_quotes
        from hyzmat.taxi_tracking.services import purge_expired_taxi_points

        from ...heartbeat import record_worker_heartbeat
        from ...push import dispatch_push, dispatch_sms_fallback

        def sweep():
            return {
                "searches": advance_searches(),
                "expired_taxi_offers": expire_offers(),
                "purged_taxi_quotes": purge_unused_quotes(),
                "closed": auto_close_due(),
                "appointment_reminders": emit_due_reminders(),
                "expired_vacancies": expire_due(),
                "application_exports": prepare_application_exports(),
                "advanced_calls": advance_calls(),
                "expired_remedial_visits": expire_remedial_visits(),
                "billing_transitions": advance_scheduled(),
                "payment_reconciliation": reconcile_pending(),
                "purged_card_descriptors": purge_deleted_cards(),
                "purged_case_evidence": purge_case_evidence(),
                "expired_taxi_points": purge_expired_taxi_points(),
            }

        if options["once"]:
            self.stdout.write(
                json.dumps(
                    {
                        **sweep(),
                        "delivered": publish_pending(),
                        "push_attempts": dispatch_push(),
                        "sms_fallbacks": dispatch_sms_fallback(),
                    }
                )
            )
            return

        running = True

        def stop(_signum, _frame):
            nonlocal running
            running = False

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        next_sweep = 0.0
        while running:
            close_old_connections()
            try:
                if monotonic() >= next_sweep:
                    sweep()
                    next_sweep = monotonic() + 5
                publish_pending()
                dispatch_push()
                dispatch_sms_fallback()
                record_worker_heartbeat()
            except (DatabaseError, RedisError, OSError):
                logger.warning('{"event":"orders.worker.dependency_retry"}')
                sleep(2)
            else:
                sleep(1)
