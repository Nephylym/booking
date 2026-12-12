from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.application.outbox import BOOKING_CONFIRMED, OutboxMessage
from app.application.ports import BookingNotifier, Clock, OutboxUnitOfWork

logger = logging.getLogger(__name__)

Handler = Callable[[dict[str, Any]], Awaitable[None]]


def default_handlers(notifier: BookingNotifier) -> dict[str, Handler]:
    async def booking_confirmed(payload: dict[str, Any]) -> None:
        await notifier.booking_confirmed(
            email=payload["email"],
            booking_id=payload["booking_id"],
            room_number=payload["room_number"],
            date_from=date.fromisoformat(payload["date_from"]),
            date_to=date.fromisoformat(payload["date_to"]),
            total_price=payload["total_price"],
        )

    return {BOOKING_CONFIRMED: booking_confirmed}


@dataclass(frozen=True, slots=True)
class RelayResult:
    sent: int = 0
    failed: int = 0


class OutboxRelay:
    """Delivers pending outbox messages; failed ones are retried on later runs."""

    def __init__(
        self,
        uow: OutboxUnitOfWork,
        handlers: Mapping[str, Handler],
        clock: Clock,
        batch_size: int = 50,
        max_attempts: int = 10,
    ) -> None:
        self._uow = uow
        self._handlers = handlers
        self._clock = clock
        self._batch_size = batch_size
        self._max_attempts = max_attempts

    async def relay_once(self) -> RelayResult:
        sent = failed = 0
        async with self._uow as uow:
            messages = await uow.outbox.fetch_pending(self._batch_size, self._max_attempts)
            processed: list[OutboxMessage] = []
            for message in messages:
                handler = self._handlers.get(message.topic)
                try:
                    if handler is None:
                        raise LookupError(f"No handler for topic {message.topic!r}")
                    await handler(message.payload)
                except Exception as exc:
                    failed += 1
                    processed.append(message.mark_failed(repr(exc)))
                    self._log_failure(processed[-1])
                else:
                    sent += 1
                    processed.append(message.mark_delivered(self._clock.now()))
            # One write for the whole batch, not one per message.
            await uow.outbox.update_many(processed)
            await uow.commit()
        return RelayResult(sent=sent, failed=failed)

    def _log_failure(self, message: OutboxMessage) -> None:
        exhausted = message.attempts >= self._max_attempts
        logger.log(
            logging.ERROR if exhausted else logging.WARNING,
            "Outbox message %s (%s) failed, attempt %s/%s%s: %s",
            message.id,
            message.topic,
            message.attempts,
            self._max_attempts,
            "; giving up" if exhausted else "",
            message.last_error,
        )
