"""Transactional outbox.

Side effects (emails) are written to the outbox table in the same transaction as
the business change, so they are never lost and never sent for a change that was
rolled back. A separate relay process delivers them afterwards (at least once).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

BOOKING_CONFIRMED = "booking_confirmed"

MAX_ERROR_LENGTH = 500


@dataclass(frozen=True, slots=True)
class OutboxMessage:
    topic: str
    payload: dict[str, Any]
    created_at: datetime
    attempts: int = 0
    last_error: str | None = None
    processed_at: datetime | None = None
    id: int | None = None

    @property
    def is_delivered(self) -> bool:
        return self.processed_at is not None

    def with_id(self, message_id: int) -> OutboxMessage:
        return replace(self, id=message_id)

    def mark_delivered(self, at: datetime) -> OutboxMessage:
        return replace(self, processed_at=at)

    def mark_failed(self, error: str) -> OutboxMessage:
        return replace(self, attempts=self.attempts + 1, last_error=error[:MAX_ERROR_LENGTH])
