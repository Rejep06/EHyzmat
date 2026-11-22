import json
import logging

from django.db import transaction

logger = logging.getLogger(__name__)


def _delay_ms(started_at, finished_at):
    return max(0, round((finished_at - started_at).total_seconds() * 1000, 2))


def _emit(event, *, committed=True, **measurements):
    message = json.dumps({"event": event, **measurements}, separators=(",", ":"))
    if committed:
        transaction.on_commit(lambda: logger.info(message), robust=True)
    else:
        logger.info(message)


def matching_wave(*, workflow, assignment_mode, invitations, rejection=None):
    _emit(
        "orders.matching.wave",
        workflow=workflow,
        assignment_mode=assignment_mode,
        outcome=rejection or ("invited" if invitations else "no_candidates"),
        invitations=invitations,
        committed=rejection is None,
    )


def matching_result(*, workflow, assignment_mode, outcome, finished_at, started_at=None):
    _emit(
        "orders.matching.result",
        workflow=workflow,
        assignment_mode=assignment_mode,
        outcome=outcome,
        duration_ms=None if started_at is None else _delay_ms(started_at, finished_at),
    )


def outbox_batch(*, oldest_at, published_at, events, delivery_targets):
    _emit(
        "notifications.outbox.published",
        events=events,
        delivery_targets=delivery_targets,
        oldest_delay_ms=_delay_ms(oldest_at, published_at),
    )
