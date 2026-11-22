import base64
import hmac
import json
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from asgiref.sync import async_to_sync
from asgiref.testing import ApplicationCommunicator
from channels.db import database_sync_to_async
from django.db import transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from jsonschema import Draft202012Validator, FormatChecker
from rest_framework.test import APIClient

from hyzmat.access_control.models import Restriction, RestrictionKind
from hyzmat.accounts.models import AuthSession, User
from hyzmat.accounts.sessions import logout, start_session
from hyzmat.asgi import application
from hyzmat.communications.services import create_order_conversation
from hyzmat.core.errors import DomainError
from hyzmat.notifications.events import event_envelope, publish_pending
from hyzmat.notifications.inbox import deliveries_for
from hyzmat.notifications.models import OutboxEvent
from hyzmat.notifications.tests.test_events import order_fixture
from hyzmat.orders.models import OrderAssignment, OrderStatus, SearchRound

from ..models import Call, CallSignal, CallStatus
from ..providers import available
from ..services import advance_calls, call_push_eligible
from ..signals import validate_signal, write_signal

TURN_SECRET = "turn-test-only-shared-secret-12345"
TURN_SETTINGS = {
    "HYZMAT_CALL_TURN_URLS": ("turn:127.0.0.1:3478?transport=udp",),
    "HYZMAT_CALL_TURN_SECRET": TURN_SECRET,
    "HYZMAT_CALL_TURN_RELAY_NETWORKS": ("127.0.0.1/32",),
}
CALLS = "/api/v1/calls"


def sdp(kind="offer"):
    return "\r\n".join(
        (
            "v=0",
            "o=- 100 2 IN IP4 127.0.0.1",
            "s=-",
            "t=0 0",
            "a=group:BUNDLE 0",
            "m=audio 9 UDP/TLS/RTP/SAVPF 111",
            "c=IN IP4 0.0.0.0",
            "a=rtcp:9 IN IP4 0.0.0.0",
            "a=ice-ufrag:frag",
            "a=ice-pwd:longerICEpasswordforaudio",
            "a=fingerprint:sha-256 " + ":".join(["AA"] * 32),
            "a=setup:" + ("actpass" if kind == "offer" else "active"),
            "a=mid:0",
            "a=sendrecv",
            "a=rtcp-mux",
            "a=rtpmap:111 opus/48000/2",
            "",
        )
    )


def frame(kind, **payload):
    return {"client_signal_id": str(uuid4()), "type": kind, "payload": payload}


def relay_frame(port=52001):
    return frame(
        "candidate",
        candidate=f"candidate:0 1 udp 123 127.0.0.1 {port} typ relay",
        sdpMid="0",
        sdpMLineIndex=0,
    )


def setup_order(customer, executor):
    order = order_fixture(customer)
    order.status = OrderStatus.ASSIGNED
    order.save(update_fields=["status"])
    now = timezone.now()
    search = SearchRound.objects.create(
        order=order,
        number=1,
        assignment_mode=order.assignment_mode,
        agreement_version=1,
        started_at=now,
        expires_at=now + timedelta(minutes=5),
        closed_at=now,
    )
    assignment = OrderAssignment.objects.create(
        order=order,
        search_round=search,
        executor=executor,
        assigned_at=now,
    )
    return create_order_conversation(assignment)


def api(tokens):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens.access_token}")
    return client


def invite(client, conversation_id, key=None):
    return client.post(
        CALLS,
        {"conversation_id": str(conversation_id)},
        format="json",
        headers={"Idempotency-Key": str(key or uuid4())},
    )


def action(client, call_id, verb, version, key=None):
    return client.post(
        f"{CALLS}/{call_id}/actions",
        {"action": verb},
        format="json",
        headers={"Idempotency-Key": str(key or uuid4()), "If-Match": f'"{version}"'},
    )


@override_settings(**TURN_SETTINGS)
class AudioCallTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.caller = User.objects.create_user("+99366123567")
        cls.callee = User.objects.create_user("+99367123567")
        cls.stranger = User.objects.create_user("+99368123567")
        cls.conversation = setup_order(cls.caller, cls.callee)
        now = timezone.now()
        cls.caller_tokens = start_session(cls.caller, uuid4(), now)
        cls.callee_tokens = start_session(cls.callee, uuid4(), now)
        cls.callee_other_tokens = start_session(cls.callee, uuid4(), now)
        cls.stranger_tokens = start_session(cls.stranger, uuid4(), now)

    def setUp(self):
        self.caller_api = api(self.caller_tokens)
        self.callee_api = api(self.callee_tokens)
        self.callee_other_api = api(self.callee_other_tokens)
        self.stranger_api = api(self.stranger_tokens)

    def create_call(self):
        response = invite(self.caller_api, self.conversation.pk)
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()["id"]

    def test_disabled_provider_is_advertised_and_does_not_create_invites(self):
        for config in (
            {"HYZMAT_CALL_TURN_SECRET": ""},
            {"HYZMAT_CALL_TURN_PROVIDER": "does.not.Exist"},
            {"HYZMAT_CALL_TURN_URLS": ("stun:127.0.0.1",)},
            {"HYZMAT_CALL_TURN_RELAY_NETWORKS": ("0.0.0.0/0",)},
        ):
            with self.settings(**config):
                self.assertFalse(available())
                response = invite(self.caller_api, self.conversation.pk)
                self.assertEqual(response.status_code, 503, response.content)
                self.assertEqual(response.json()["error"]["code"], "PROVIDER_UNAVAILABLE")
        self.assertFalse(Call.objects.exists())
        self.assertFalse(OutboxEvent.objects.filter(topic="call.updated").exists())

    def test_two_device_call_lifecycle_version_and_private_event_scope(self):
        key = uuid4()
        created = invite(self.caller_api, self.conversation.pk, key)
        self.assertEqual(created.status_code, 201, created.content)
        call_id = created.json()["id"]
        self.assertEqual(created["ETag"], '"1"')
        self.assertEqual(invite(self.caller_api, self.conversation.pk, key).json(), created.json())
        self.assertEqual(self.stranger_api.get(f"{CALLS}/{call_id}").status_code, 404)
        self.assertEqual(self.stranger_api.get(CALLS).json()["results"], [])
        self.assertEqual(self.callee_api.get(CALLS).json()["results"][0]["id"], call_id)
        self.assertEqual(self.caller_api.post(f"{CALLS}/{call_id}/relay").status_code, 409)

        invite_event = OutboxEvent.objects.get(topic="call.updated")
        self.assertEqual(
            event_envelope(invite_event)["payload"], {"conversation_id": str(self.conversation.pk)}
        )
        self.assertEqual(publish_pending(), 1)
        self.assertTrue(call_push_eligible(deliveries_for(self.callee).get()))
        self.assertFalse(call_push_eligible(deliveries_for(self.caller).get()))
        self.assertFalse(deliveries_for(self.stranger).exists())

        self.assertEqual(action(self.caller_api, call_id, "ACCEPT", 1).status_code, 409)
        ring_key = uuid4()
        ringing = action(self.callee_api, call_id, "RING", 1, ring_key)
        self.assertEqual(ringing.json()["status"], CallStatus.RINGING, ringing.content)
        self.assertFalse(call_push_eligible(deliveries_for(self.callee).get()))
        self.assertEqual(
            action(self.callee_api, call_id, "RING", 1, ring_key).json(), ringing.json()
        )
        self.assertEqual(action(self.callee_api, call_id, "ACCEPT", 1, ring_key).status_code, 409)
        self.assertEqual(action(self.callee_api, call_id, "ACCEPT", 1).status_code, 412)
        accepted = action(self.callee_api, call_id, "ACCEPT", 2)
        self.assertEqual(accepted.json()["status"], CallStatus.ACCEPTED, accepted.content)
        self.assertEqual(action(self.callee_other_api, call_id, "END", 3).status_code, 409)
        self.assertEqual(self.callee_other_api.post(f"{CALLS}/{call_id}/relay").status_code, 409)
        self.assertEqual(
            self.callee_other_api.get(f"{CALLS}/{call_id}").json()["available_actions"], []
        )

        relay = self.caller_api.post(f"{CALLS}/{call_id}/relay")
        self.assertEqual(relay.status_code, 200, relay.content)
        self.assertEqual(self.caller_api.post(f"{CALLS}/{call_id}/relay").json(), relay.json())
        self.assertEqual(relay["Cache-Control"], "no-store")
        self.assertEqual(relay.json()["ice_transport_policy"], "relay")
        ice = relay.json()["ice_servers"][0]
        self.assertEqual(ice["urls"], list(TURN_SETTINGS["HYZMAT_CALL_TURN_URLS"]))
        self.assertNotIn(str(self.caller.pk), ice["username"])
        expected = hmac.digest(TURN_SECRET.encode(), ice["username"].encode(), "sha1")
        self.assertEqual(base64.b64decode(ice["credential"]), expected)

        self.assertEqual(action(self.caller_api, call_id, "MEDIA_CONNECTED", 3).status_code, 409)
        call = Call.objects.get(pk=call_id)
        write_signal(self.caller, call.caller_device_id, call_id, frame("offer", sdp=sdp()))
        write_signal(
            self.callee, call.callee_device_id, call_id, frame("answer", sdp=sdp("answer"))
        )
        write_signal(self.caller, call.caller_device_id, call_id, relay_frame())
        self.assertEqual(action(self.caller_api, call_id, "MEDIA_CONNECTED", 3).status_code, 409)
        write_signal(self.callee, call.callee_device_id, call_id, relay_frame(52002))
        first = action(self.caller_api, call_id, "MEDIA_CONNECTED", 3)
        self.assertEqual(first.json()["status"], CallStatus.ACCEPTED, first.content)
        connected = action(self.callee_api, call_id, "MEDIA_CONNECTED", 4)
        self.assertEqual(connected.json()["status"], CallStatus.CONNECTED, connected.content)
        ended = action(self.caller_api, call_id, "END", 5)
        self.assertEqual(ended.json()["status"], CallStatus.ENDED, ended.content)
        self.assertFalse(CallSignal.objects.exists())
        self.assertEqual(self.caller_api.post(f"{CALLS}/{call_id}/relay").status_code, 409)
        self.assertEqual(invite(self.caller_api, self.conversation.pk).status_code, 429)

    def test_worker_expires_calls_and_rechecks_active_assignment_and_restrictions(self):
        pending = self.create_call()
        Call.objects.filter(pk=pending).update(deadline_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(advance_calls(), 1)
        self.assertEqual(Call.objects.get(pk=pending).status, CallStatus.MISSED)
        Call.objects.filter(pk=pending).update(created_at=timezone.now() - timedelta(minutes=2))
        next_call = self.create_call()
        self.assertEqual(action(self.callee_api, next_call, "ACCEPT", 1).status_code, 200)
        Call.objects.filter(pk=next_call).update(deadline_at=timezone.now() - timedelta(seconds=1))
        with (
            self.assertLogs("hyzmat.calls.services", level="WARNING") as logs,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.assertEqual(advance_calls(), 1)
        self.assertEqual(
            [json.loads(record.getMessage()) for record in logs.records],
            [{"event": "calls.media.failed", "reason": "MEDIA_UNAVAILABLE"}],
        )
        self.assertEqual(Call.objects.get(pk=next_call).reason, "MEDIA_UNAVAILABLE")
        Call.objects.filter(pk=next_call).update(created_at=timezone.now() - timedelta(minutes=2))
        blocked = self.create_call()
        Restriction.objects.create(
            user=self.callee,
            kind=RestrictionKind.ACTION,
            action="calls.use",
            reason="Case restriction",
            issued_by=self.caller,
            starts_at=timezone.now(),
        )
        self.assertEqual(self.callee_api.get(f"{CALLS}/{blocked}").status_code, 404)
        self.assertEqual(advance_calls(), 1)
        self.assertEqual(Call.objects.get(pk=blocked).reason, "PARTICIPANT_UNAVAILABLE")
        self.assertEqual(advance_calls(), 0)

    def test_sdp_and_ice_reject_non_relay_paths_and_strip_metadata(self):
        value = sdp()
        for bad in (
            value.replace("m=audio", "m=video"),
            value.replace("c=IN IP4 0.0.0.0", "c=IN IP4 192.168.1.1"),
            value.replace("a=rtcp-mux", "a=candidate:0 1 udp 123 192.168.1.1 4567 typ host"),
        ):
            with self.assertRaises(DomainError):
                validate_signal(frame("offer", sdp=bad))
        relay = "candidate:0 1 udp 123 127.0.0.1 52001 typ relay raddr 192.168.1.1 rport 9999"
        payload = {"candidate": relay, "sdpMid": "0", "sdpMLineIndex": 0}
        self.assertEqual(
            validate_signal(frame("candidate", **payload))[2]["candidate"],
            "candidate:0 1 udp 123 127.0.0.1 52001 typ relay",
        )
        for invalid in (
            relay.replace("typ relay", "typ srflx"),
            relay.replace("127.0.0.1", "192.0.2.1"),
        ):
            with self.assertRaises(DomainError):
                validate_signal(frame("candidate", **{**payload, "candidate": invalid}))

    def test_signal_contract_distinguishes_direction_and_rejects_invalid_frames(self):
        path = Path(__file__).resolve().parents[4] / "contracts" / "call-signals.json"
        schema = json.loads(path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        root = Draft202012Validator(schema, format_checker=FormatChecker())
        ingress = root.evolve(schema={**schema, "oneOf": [{"$ref": "#/$defs/clientSignal"}]})
        egress = root.evolve(schema={**schema, "oneOf": [{"$ref": "#/$defs/serverFrame"}]})
        offer = frame("offer", sdp=sdp())
        ingress.validate(offer)
        ingress.validate(relay_frame())
        egress.validate({**offer, "sequence": 1})
        egress.validate(
            {"type": "ack", "sequence": 1, "client_signal_id": offer["client_signal_id"]}
        )
        egress.validate({"type": "error", "code": "BAD_REQUEST"})
        self.assertFalse(egress.is_valid(offer))
        self.assertFalse(ingress.is_valid({**offer, "sequence": 1}))
        self.assertFalse(ingress.is_valid({**offer, "type": "candidate"}))
        self.assertFalse(egress.is_valid({**offer, "sequence": 97}))


@override_settings(**TURN_SETTINGS)
class AudioCallSocketTests(TransactionTestCase):
    def test_signals_reach_only_pinned_peer_and_revocation_closes_live_socket(self):
        caller = User.objects.create_user("+99366123567")
        callee = User.objects.create_user("+99367123567")
        conversation = setup_order(caller, callee)
        with transaction.atomic():
            caller_tokens = start_session(caller, uuid4(), timezone.now())
            callee_tokens = start_session(callee, uuid4(), timezone.now())
            wrong_device = start_session(callee, uuid4(), timezone.now())
        created = invite(api(caller_tokens), conversation.pk)
        self.assertEqual(created.status_code, 201, created.content)
        call_id = created.json()["id"]
        accepted = action(api(callee_tokens), call_id, "ACCEPT", 1)
        self.assertEqual(accepted.status_code, 200, accepted.content)

        async def connect(tokens, query=b""):
            socket = ApplicationCommunicator(
                application,
                {
                    "type": "websocket",
                    "path": f"/ws/v1/calls/{call_id}/signals",
                    "scheme": "wss",
                    "query_string": query,
                    "headers": [
                        (b"host", b"testserver"),
                        (b"authorization", f"Bearer {tokens.access_token}".encode()),
                    ],
                },
            )
            await socket.send_input({"type": "websocket.connect"})
            return socket, await socket.receive_output(timeout=2)

        async def disconnect(socket):
            await socket.send_input({"type": "websocket.disconnect", "code": 1000})
            await socket.wait(timeout=2)

        async def scenario():
            wrong, denied = await connect(wrong_device)
            self.assertEqual(denied["code"], 4403)
            await disconnect(wrong)
            sender, first = await connect(caller_tokens)
            peer, second = await connect(callee_tokens)
            try:
                self.assertEqual(
                    (first["type"], second["type"]), ("websocket.accept", "websocket.accept")
                )
                offer = frame("offer", sdp=sdp())
                for _ in range(2):
                    await sender.send_input(
                        {"type": "websocket.receive", "text": json.dumps(offer)}
                    )
                    ack = json.loads((await sender.receive_output(timeout=2))["text"])
                    self.assertEqual((ack["type"], ack["sequence"]), ("ack", 1))
                incoming = json.loads((await peer.receive_output(timeout=2))["text"])
                self.assertEqual(incoming, {**offer, "sequence": 1})
                self.assertTrue(await peer.receive_nothing(timeout=0.05))
                await disconnect(peer)
                peer, second = await connect(callee_tokens, query=b"after=1")
                self.assertEqual(second["type"], "websocket.accept")
                self.assertTrue(await peer.receive_nothing(timeout=0.05))

                @database_sync_to_async
                def revoke():
                    logout(AuthSession.objects.get(pk=callee_tokens.session_id))

                await revoke()
                self.assertEqual((await peer.receive_output(timeout=2))["code"], 4401)
                self.assertEqual((await sender.receive_output(timeout=2))["code"], 4403)
            finally:
                await disconnect(sender)
                await disconnect(peer)

        with patch("hyzmat.calls.consumers.POLL_SECONDS", 0.01):
            async_to_sync(scenario)()
