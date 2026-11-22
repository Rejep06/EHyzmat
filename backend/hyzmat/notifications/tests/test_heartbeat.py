from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from ..heartbeat import HEARTBEAT_KEY, record_worker_heartbeat


class WorkerHeartbeatTests(TestCase):
    def test_once_is_not_a_continuous_heartbeat(self):
        cache.delete(HEARTBEAT_KEY)
        self.addCleanup(cache.delete, HEARTBEAT_KEY)
        call_command("run_order_worker", once=True)
        with self.assertRaisesMessage(CommandError, "No recent success"):
            call_command("check_order_worker")
        record_worker_heartbeat()
        call_command("check_order_worker")
