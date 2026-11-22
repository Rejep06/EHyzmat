import json
from unittest.mock import patch
from uuid import UUID

from django.db import OperationalError, connection
from django.test import SimpleTestCase, TestCase, override_settings
from redis.exceptions import ConnectionError as RedisConnectionError


class OperationalResponseTests(SimpleTestCase):
    def assert_error(self, response, http_status: int, code: str, *, retryable: bool = False):
        self.assertEqual(response.status_code, http_status)
        self.assertEqual(response["Cache-Control"], "no-store")
        error = response.json()["error"]
        self.assertEqual(set(error), {"code", "message", "fields", "request_id", "retryable"})
        self.assertEqual(error["code"], code)
        self.assertEqual(error["request_id"], response["X-Request-ID"])
        self.assertEqual(error["fields"], {})
        self.assertIs(error["retryable"], retryable)
        self.assertEqual(UUID(error["request_id"]).version, 4)

    @patch("hyzmat.core.views.dependencies_ready")
    def test_liveness_does_not_check_backing_services(self, readiness):
        first = self.client.get("/health/live", headers={"X-Request-ID": "untrusted-input"})
        second = self.client.get("/health/live")

        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json(), {"status": "ok"})
        self.assertEqual(first["Cache-Control"], "no-store")
        self.assertEqual(first["X-Frame-Options"], "DENY")
        self.assertEqual(UUID(first["X-Request-ID"]).version, 4)
        self.assertNotEqual(first["X-Request-ID"], second["X-Request-ID"])
        readiness.assert_not_called()

    def test_invalid_method_and_unsupported_media_type_are_json_errors(self):
        self.assert_error(self.client.post("/health/live"), 405, "METHOD_NOT_ALLOWED")
        self.assert_error(
            self.client.get("/health/ready", headers={"Accept": "text/html"}),
            406,
            "NOT_ACCEPTABLE",
        )

    @override_settings(ALLOWED_HOSTS=["testserver"])
    def test_unknown_path_and_disallowed_host_are_json_errors(self):
        self.assert_error(self.client.get("/api/v1/unknown-test-resource"), 404, "NOT_FOUND")
        self.assert_error(
            self.client.get("/health/live", headers={"Host": "evil.invalid"}),
            400,
            "BAD_REQUEST",
        )

    def test_request_log_uses_route_and_never_logs_query_data(self):
        with self.assertLogs("hyzmat.core.middleware", level="INFO") as captured:
            response = self.client.get("/health/live?otp=never-log-this")
            unknown_method = self.client.generic("UNRECOGNIZED-METHOD", "/health/live")
        event = json.loads(captured.records[0].getMessage())

        self.assertEqual(event["request_id"], response["X-Request-ID"])
        self.assertEqual(event["route"], "health/live")
        self.assertEqual(event["status"], 200)
        self.assertEqual(event["method"], "GET")
        self.assertNotIn("never-log-this", captured.output[0])
        self.assertEqual(unknown_method.status_code, 405)
        self.assertEqual(json.loads(captured.records[1].getMessage())["method"], "OTHER")
        self.assertNotIn("UNRECOGNIZED-METHOD", captured.output[1])

    @patch("hyzmat.core.health.connection")
    def test_readiness_error_is_retryable_and_redacts_database_details(self, database):
        database.cursor.side_effect = OperationalError("sensitive")
        with self.assertLogs("hyzmat.core.health", level="WARNING") as captured:
            response = self.client.get("/health/ready")

        self.assert_error(response, 503, "SERVICE_UNAVAILABLE", retryable=True)
        self.assertNotIn("sensitive", response.content.decode())
        self.assertNotIn("sensitive", captured.output[0])
        self.assertEqual(json.loads(captured.records[0].getMessage())["dependency"], "postgresql")


class BackingServicesTests(TestCase):
    def test_real_postgresql_postgis_and_redis_make_the_api_ready(self):
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT current_setting('server_version_num')::int / 10000,
                       ST_SRID(ST_SetSRID(ST_MakePoint(0, 0), 4326))
                """
            )
            self.assertEqual(cursor.fetchone(), (17, 4326))

        response = self.client.get("/health/ready")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_missing_initial_migration_is_not_ready(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM django_migrations WHERE app = %s AND name = %s",
                ["core", "0001_database_extensions"],
            )
            self.assertEqual(cursor.rowcount, 1)

        self.assertEqual(self.client.get("/health/live").status_code, 200)
        response = self.client.get("/health/ready")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "SERVICE_UNAVAILABLE")

    def test_stage_zero_database_is_not_ready_for_stage_one(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM django_migrations WHERE app = %s AND name = %s",
                ["accounts", "0001_initial"],
            )
            self.assertEqual(cursor.rowcount, 1)

        self.assertEqual(self.client.get("/health/live").status_code, 200)
        self.assertEqual(self.client.get("/health/ready").status_code, 503)

    @patch("hyzmat.core.health.cache")
    def test_redis_failure_is_not_ready(self, cache):
        cache.has_key.side_effect = RedisConnectionError("sensitive")
        with self.assertLogs("hyzmat.core.health", level="WARNING") as captured:
            response = self.client.get("/health/ready")

        self.assertEqual(response.status_code, 503)
        self.assertNotIn("sensitive", response.content.decode())
        self.assertEqual(json.loads(captured.records[0].getMessage())["dependency"], "redis")
