import json
from pathlib import Path
from unittest import TestCase
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker

from hyzmat.notifications.models import EventTopic

EVENT_CONTEXT_KEYS = {
    "order.published": None,
    "order.assigned": None,
    "order.updated": None,
    "order.cancelled": None,
    "delivery.delivered": None,
    "delivery.returned": None,
    "offer.created": "order_id",
    "agreement.proposed": "order_id",
    "agreement.accepted": "order_id",
    "message.created": "conversation_id",
    "call.updated": "conversation_id",
    "entitlements.changed": None,
    "complaint.updated": None,
    "restriction.updated": None,
    "remedial.updated": None,
    "coverage.updated": "order_id",
    "appointment.booked": None,
    "appointment.rescheduled": None,
    "appointment.cancelled": None,
    "appointment.reminder": None,
    "vacancy.published": None,
    "vacancy.closed": None,
    "job.application.created": "vacancy_id",
    "job.application.updated": "vacancy_id",
    "job.message.created": "conversation_id",
}


def sample(event_type: str, context_key: str | None) -> dict:
    return {
        "event_id": str(uuid4()),
        "type": event_type,
        "schema_version": 1,
        "entity_id": str(uuid4()),
        "entity_version": 1,
        "occurred_at": "2026-11-10T02:00:00Z",
        "payload": {context_key: str(uuid4())} if context_key else {},
    }


class EventContractTests(TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[4] / "contracts" / "events.json"
        cls.schema = json.loads(path.read_text(encoding="utf-8"))
        cls.validator = Draft202012Validator(cls.schema, format_checker=FormatChecker())

    def test_schema_lists_all_planned_event_types(self):
        Draft202012Validator.check_schema(self.schema)
        self.assertEqual(self.schema["x-implementation-status"], "complete")
        self.assertCountEqual(self.schema["x-implemented-stage-8"], EventTopic.values)
        self.assertEqual(set(self.schema["x-event-streams"]), set(EVENT_CONTEXT_KEYS))
        schema_types = [
            event_type
            for branch in self.schema["oneOf"]
            for event_type in branch["properties"]["type"]["enum"]
        ]
        self.assertCountEqual(schema_types, EVENT_CONTEXT_KEYS.keys())

    def test_every_event_has_a_closed_payload(self):
        for event_type, context_key in EVENT_CONTEXT_KEYS.items():
            with self.subTest(event_type=event_type):
                event = sample(event_type, context_key)
                self.validator.validate(event)
                if context_key:
                    self.assertFalse(self.validator.is_valid({**event, "payload": {}}))
                for key in ("phone", "text", "otp", "resume", "gps"):
                    payload = {**event["payload"], key: "private"}
                    self.assertFalse(self.validator.is_valid({**event, "payload": payload}), key)

    def test_requires_utc_and_known_envelope_version(self):
        event = sample("order.updated", None)
        self.assertFalse(self.validator.is_valid({**event, "occurred_at": "garbageZ"}))
        invalid_fields = {
            "occurred_at": "2026-11-10T07:00:00+05:00",
            "entity_id": "invalid-uuid",
            "entity_version": 0,
            "schema_version": 2,
            "type": "unknown.event",
        }
        for field, value in invalid_fields.items():
            with self.subTest(field=field):
                self.assertFalse(self.validator.is_valid({**event, field: value}))
