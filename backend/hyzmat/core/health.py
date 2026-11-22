import json
import logging

from django.core.cache import cache
from django.db import DatabaseError, connection
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)
REQUIRED_INITIAL_MIGRATIONS = (
    "access_control",
    "accounts",
    "appointments",
    "audit",
    "billing",
    "calls",
    "case_evidence",
    "cases",
    "catalog",
    "communications",
    "delivery",
    "executors",
    "geo",
    "home_services",
    "insurance",
    "jobs",
    "notifications",
    "orders",
    "partner_rewards",
    "payments",
    "reputation",
    "sessions",
    "taxi",
    "taxi_tracking",
)
REQUIRED_MIGRATIONS = (
    ("core", "0001_database_extensions"),
    *((app, "0001_initial") for app in REQUIRED_INITIAL_MIGRATIONS),
    ("access_control", "0002_stage7_sanctions"),
    ("access_control", "0003_stage8_permissions"),
    ("access_control", "0004_manual_otp_permission"),
    ("access_control", "0005_admin_api_permissions"),
    ("audit", "0002_scoped_activity_export"),
    ("audit", "0003_accesslog_purpose"),
    ("accounts", "0002_manual_otp_recipient"),
    ("billing", "0002_backfill_and_immutability"),
    ("insurance", "0002_immutable_records"),
    ("insurance", "0003_admin_history_provenance"),
    ("payments", "0002_immutable_ledger"),
    ("payments", "0003_saved_card_descriptors"),
    ("partner_rewards", "0002_immutable_ledger"),
    ("home_services", "0002_immutable_agreement_versions"),
    ("executors", "0002_vehicle_luggage_capacity_vehicle_passenger_capacity_and_more"),
    ("notifications", "0002_alter_outboxevent_topic"),
    ("notifications", "0003_alter_outboxevent_topic"),
    ("notifications", "0004_alter_outboxevent_topic"),
    ("notifications", "0005_job_event_scopes"),
    ("notifications", "0006_stage7_events_and_push"),
    ("notifications", "0007_push_sms_fallback"),
    ("notifications", "0008_stage8_event_scopes"),
    ("notifications", "0009_admin_history_provenance"),
    ("orders", "0002_invitation_executor_service_order_dispatch_at_and_more"),
    ("orders", "0003_remedial_capacity"),
    ("taxi", "0002_immutable_trip_terms"),
    ("taxi", "0003_pricing_quotes"),
    ("delivery", "0002_immutable_delivery_terms"),
    ("delivery", "0003_immutable_delivery_policy"),
    ("appointments", "0002_immutable_booking_revisions"),
    ("jobs", "0002_immutable_applications"),
    ("jobs", "0003_immutable_resumes"),
    ("jobs", "0004_immutable_vacancy_revisions"),
    ("jobs", "0005_immutable_moderation"),
    ("jobs", "0006_vacancy_search_indexes"),
    ("jobs", "0007_admin_vacancy_interventions"),
)


def dependencies_ready(request_id: str) -> bool:
    dependency = "postgresql"
    try:
        with connection.cursor() as cursor:
            apps, names = zip(*REQUIRED_MIGRATIONS, strict=True)
            cursor.execute(
                """
                SELECT
                    (SELECT COUNT(*) = 2 FROM pg_extension
                     WHERE extname IN ('postgis', 'btree_gist'))
                    AND NOT EXISTS (
                        SELECT 1 FROM unnest(%s::text[], %s::text[]) AS required(app, name)
                        WHERE NOT EXISTS (
                            SELECT 1 FROM django_migrations AS applied
                            WHERE applied.app = required.app AND applied.name = required.name
                        )
                    )
                """,
                [list(apps), list(names)],
            )
            database_ready = cursor.fetchone()[0]
        if database_ready:
            dependency = "redis"
            cache.has_key("health:readiness")
            return True
    except (DatabaseError, RedisError, OSError):
        pass

    logger.warning(
        json.dumps(
            {
                "event": "health.dependency_unavailable",
                "request_id": request_id,
                "dependency": dependency,
            }
        )
    )
    return False
