"""Idempotent email delivery against real PostgreSQL."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from sqlmodel.ext.asyncio.session import AsyncSession

from app.application.email_delivery import (
    ClaimResult,
    DeliveryInProgressError,
    OutgoingEmail,
)
from app.application.services.email_delivery import EmailDeliveryService
from app.infrastructure.config import get_settings
from app.infrastructure.db.email_deliveries import SqlEmailDeliveryLog
from tests.fakes import FakeEmailSender, FixedClock
from tests.integration.conftest import DATABASE_URL

NOW = datetime(2030, 1, 1, 12, tzinfo=UTC)
EMAIL = OutgoingEmail(
    "booking_confirmed:1", "guest@example.com", "Booking #1", "Hello", "<booking-1@example.com>"
)


@pytest.fixture
def log(session_factory: async_sessionmaker[AsyncSession]) -> SqlEmailDeliveryLog:
    return SqlEmailDeliveryLog(session_factory)


async def test_claim_rules(log: SqlEmailDeliveryLog) -> None:
    lease = NOW + timedelta(minutes=2)
    key = "booking_confirmed:1"

    assert await log.claim(key, "a@example.com", NOW, lease) is ClaimResult.CLAIMED
    assert await log.claim(key, "a@example.com", NOW, lease) is ClaimResult.IN_PROGRESS

    await log.mark_failed(key, "boom", NOW)
    assert await log.claim(key, "a@example.com", NOW, lease) is ClaimResult.CLAIMED

    await log.mark_sent(key, NOW)
    later = NOW + timedelta(days=30)
    assert await log.claim(key, "a@example.com", later, later) is ClaimResult.ALREADY_SENT


async def test_expired_lease_can_be_taken_over(log: SqlEmailDeliveryLog) -> None:
    key = "booking_confirmed:2"
    await log.claim(key, "a@example.com", NOW, NOW + timedelta(minutes=2))

    after_lease = NOW + timedelta(minutes=3)
    claim = await log.claim(key, "a@example.com", after_lease, after_lease + timedelta(minutes=2))

    assert claim is ClaimResult.CLAIMED


async def test_concurrent_workers_send_once(log: SqlEmailDeliveryLog) -> None:
    sender = FakeEmailSender(delay=0.05)
    workers = [EmailDeliveryService(log, sender, FixedClock()) for _ in range(5)]

    results = await asyncio.gather(*(w.deliver(EMAIL) for w in workers), return_exceptions=True)

    assert sender.sent == [EMAIL]
    assert sum(isinstance(r, DeliveryInProgressError) for r in results) == 4


async def test_status_is_constrained(log: SqlEmailDeliveryLog, engine: AsyncEngine) -> None:
    await log.claim("k", "a@example.com", NOW, NOW + timedelta(minutes=1))
    with pytest.raises(IntegrityError):
        async with engine.begin() as connection:
            await connection.execute(text("UPDATE email_deliveries SET status = 'sent'"))


# ---------- the real Celery task, run in-process ----------


@pytest.fixture
def task_settings(monkeypatch: pytest.MonkeyPatch, engine: AsyncEngine) -> Iterator[None]:
    assert DATABASE_URL
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
    monkeypatch.setenv("SECRET_KEY", "s" * 32)
    monkeypatch.setenv("EMAIL_SENDER", "noreply@example.com")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_celery_task_sends_each_booking_email_once(task_settings: None) -> None:
    kwargs = {
        "email": "guest@example.com",
        "booking_id": 42,
        "room_number": "101",
        "date_from": "2030-01-10",
        "date_to": "2030-01-13",
        "total_price": 300,
    }
    # Imported here: the Celery app reads settings when it is first imported.
    from app.infrastructure.notifications import tasks

    with patch("app.infrastructure.notifications.email.SmtpEmailSender._send_blocking") as smtp:
        first = tasks.send_booking_email.apply(kwargs=kwargs).get()
        second = tasks.send_booking_email.apply(kwargs=kwargs).get()

    assert (first, second) == ("sent", "already sent")
    smtp.assert_called_once()
    assert smtp.call_args.args[0]["Message-ID"] == "<booking-42.confirmation@example.com>"
