from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta

from app.application.email_delivery import (
    ClaimResult,
    DeliveryInProgressError,
    OutgoingEmail,
)
from app.application.ports import Clock, EmailDeliveryLog, EmailSender

logger = logging.getLogger(__name__)

# How long a worker may hold a claim. If it dies mid-send, another worker can
# take over once the lease ends. Must be longer than one SMTP send.
DEFAULT_LEASE_SECONDS = 120
MAX_ERROR_LENGTH = 500


@dataclass(frozen=True, slots=True)
class DeliveryOutcome:
    sent: bool
    reason: str


class EmailDeliveryService:
    """Sends each email at most once per idempotency key, however often it is asked."""

    def __init__(
        self,
        log: EmailDeliveryLog,
        sender: EmailSender,
        clock: Clock,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
    ) -> None:
        self._log = log
        self._sender = sender
        self._clock = clock
        self._lease_seconds = lease_seconds

    async def deliver(self, email: OutgoingEmail) -> DeliveryOutcome:
        now = self._clock.now()
        claim = await self._log.claim(
            email.idempotency_key,
            email.recipient,
            now=now,
            lease_until=now + timedelta(seconds=self._lease_seconds),
        )

        if claim is ClaimResult.ALREADY_SENT:
            logger.info("Email %s was already sent; skipping duplicate", email.idempotency_key)
            return DeliveryOutcome(sent=False, reason="already sent")
        if claim is ClaimResult.IN_PROGRESS:
            raise DeliveryInProgressError(email.idempotency_key, self._lease_seconds)

        try:
            await self._sender.send(email)
        except Exception as exc:
            await self._log.mark_failed(
                email.idempotency_key, repr(exc)[:MAX_ERROR_LENGTH], self._clock.now()
            )
            raise

        await self._log.mark_sent(email.idempotency_key, self._clock.now())
        logger.info("Email %s sent to %s", email.idempotency_key, email.recipient)
        return DeliveryOutcome(sent=True, reason="sent")
