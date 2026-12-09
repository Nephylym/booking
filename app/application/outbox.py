"""Transactional outbox.

Side effects (emails) are written to the outbox table in the same transaction as
the business change, so they are never lost and never sent for a change that was
rolled back. A separate relay process delivers them afterwards (at least once).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

BOOKING_CONFIRMED = "booking_confirmed"


@dataclass(slots=True)
class OutboxMessage:
    topic: str
    payload: dict[str, Any]
    created_at: datetime
    attempts: int = 0
    last_error: str | None = None
    processed_at: datetime | None = None
    id: int | None = None
