from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.application.outbox import BOOKING_CONFIRMED
from app.application.ports import BookingNotifier, Clock, UnitOfWork

logger = logging.getLogger(__name__)

Handler = Callable[[dict[str, Any]], Awaitable[None]]

MAX_ERROR_LENGTH = 500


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
        uow: UnitOfWork,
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
            for message in messages:
                handler = self._handlers.get(message.topic)
                try:
                    if handler is None:
                        raise LookupError(f"No handler for topic {message.topic!r}")
                    await handler(message.payload)
                except Exception as exc:
                    failed += 1
                    message.attempts += 1
                    message.last_error = repr(exc)[:MAX_ERROR_LENGTH]
                    level = (
                        logging.ERROR if message.attempts >= self._max_attempts else logging.WARNING
                    )
                    logger.log(
                        level,
                        "Outbox message %s (%s) failed, attempt %s/%s: %s",
                        message.id,
                        message.topic,
                        message.attempts,
                        self._max_attempts,
                        message.last_error,
                    )
                else:
                    sent += 1
                    message.processed_at = self._clock.now()
                await uow.outbox.update(message)
            await uow.commit()
        return RelayResult(sent=sent, failed=failed)
