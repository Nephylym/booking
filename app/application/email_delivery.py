"""Idempotent email delivery.

The outbox and Celery deliver tasks *at least once*: the same task can arrive
twice (a broker redelivery, a retry after a timeout, two workers). Every email
therefore has an idempotency key, and the `email_deliveries` table records what
happened to it. Before sending, a worker atomically claims the key; only the
worker holding the claim sends, and a key marked as sent is never sent again.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class DeliveryStatus(StrEnum):
    SENDING = "sending"  # claimed by a worker until lease_until
    SENT = "sent"
    FAILED = "failed"  # the last attempt failed; may be claimed again


class ClaimResult(StrEnum):
    CLAIMED = "claimed"  # this worker must send the email now
    ALREADY_SENT = "already_sent"  # duplicate task: do nothing
    IN_PROGRESS = "in_progress"  # another worker holds a live claim: check later


@dataclass(frozen=True, slots=True)
class OutgoingEmail:
    idempotency_key: str
    recipient: str
    subject: str
    body: str
    message_id: str  # stable Message-ID header, so mail systems can also spot duplicates


def booking_confirmation_key(booking_id: int) -> str:
    return f"booking_confirmed:{booking_id}"


class DeliveryInProgressError(Exception):
    """Another worker is sending this email right now; retry after its lease ends."""

    def __init__(self, key: str, retry_after_seconds: int) -> None:
        super().__init__(f"Email {key} is being sent by another worker")
        self.retry_after_seconds = retry_after_seconds
