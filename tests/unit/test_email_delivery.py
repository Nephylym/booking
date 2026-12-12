"""Idempotent delivery: one email per key, no matter how many tasks ask for it."""

import asyncio
from datetime import timedelta

import pytest

from app.application.email_delivery import (
    ClaimResult,
    DeliveryInProgressError,
    DeliveryStatus,
    OutgoingEmail,
)
from app.application.services.email_delivery import EmailDeliveryService
from tests.fakes import FakeEmailDeliveryLog, FakeEmailSender, FixedClock

EMAIL = OutgoingEmail(
    idempotency_key="booking_confirmed:1",
    recipient="guest@example.com",
    subject="Booking #1 confirmed",
    body="Hello",
    message_id="<booking-1.confirmation@example.com>",
)


@pytest.fixture
def log() -> FakeEmailDeliveryLog:
    return FakeEmailDeliveryLog()


@pytest.fixture
def sender() -> FakeEmailSender:
    return FakeEmailSender()


@pytest.fixture
def service(
    log: FakeEmailDeliveryLog, sender: FakeEmailSender, clock: FixedClock
) -> EmailDeliveryService:
    return EmailDeliveryService(log, sender, clock, lease_seconds=120)


async def test_first_delivery_sends_and_records(
    service: EmailDeliveryService, log: FakeEmailDeliveryLog, sender: FakeEmailSender
) -> None:
    outcome = await service.deliver(EMAIL)

    assert outcome.sent is True
    assert sender.sent == [EMAIL]
    record = log.records[EMAIL.idempotency_key]
    assert record.status is DeliveryStatus.SENT
    assert record.sent_at is not None


async def test_duplicate_task_is_skipped(
    service: EmailDeliveryService, sender: FakeEmailSender
) -> None:
    await service.deliver(EMAIL)

    outcome = await service.deliver(EMAIL)

    assert (outcome.sent, outcome.reason) == (False, "already sent")
    assert len(sender.sent) == 1


async def test_parallel_tasks_send_once(
    service: EmailDeliveryService, sender: FakeEmailSender
) -> None:
    sender.delay = 0.01  # all five tasks start before the first one finishes
    results = await asyncio.gather(
        *(service.deliver(EMAIL) for _ in range(5)), return_exceptions=True
    )

    assert len(sender.sent) == 1
    assert sum(isinstance(r, DeliveryInProgressError) for r in results) == 4


async def test_in_progress_tells_when_to_retry(
    service: EmailDeliveryService, log: FakeEmailDeliveryLog, clock: FixedClock
) -> None:
    await log.claim(EMAIL.idempotency_key, EMAIL.recipient, clock.now(), clock.now() + timedelta(1))
    with pytest.raises(DeliveryInProgressError) as error:
        await service.deliver(EMAIL)
    assert error.value.retry_after_seconds == 120


async def test_failed_send_can_be_retried(
    service: EmailDeliveryService, log: FakeEmailDeliveryLog, sender: FakeEmailSender
) -> None:
    sender.fail = True
    with pytest.raises(ConnectionError):
        await service.deliver(EMAIL)
    record = log.records[EMAIL.idempotency_key]
    assert record.status is DeliveryStatus.FAILED
    assert "SMTP server is down" in (record.last_error or "")

    sender.fail = False
    assert (await service.deliver(EMAIL)).sent is True
    assert log.records[EMAIL.idempotency_key].attempts == 2
    assert len(sender.sent) == 1


async def test_crashed_worker_is_taken_over_after_lease(
    service: EmailDeliveryService,
    log: FakeEmailDeliveryLog,
    sender: FakeEmailSender,
    clock: FixedClock,
) -> None:
    # A worker claimed the email and died before sending or recording anything.
    lease_end = clock.now() + timedelta(seconds=120)
    assert await log.claim(EMAIL.idempotency_key, EMAIL.recipient, clock.now(), lease_end) == (
        ClaimResult.CLAIMED
    )

    with pytest.raises(DeliveryInProgressError):
        await service.deliver(EMAIL)  # lease still running: wait

    clock.current += timedelta(days=1)  # lease is over
    assert (await service.deliver(EMAIL)).sent is True
    assert len(sender.sent) == 1


async def test_different_keys_are_independent(
    service: EmailDeliveryService, sender: FakeEmailSender
) -> None:
    other = OutgoingEmail("booking_confirmed:2", "x@example.com", "s", "b", "<2@example.com>")
    await service.deliver(EMAIL)
    await service.deliver(other)
    assert [e.idempotency_key for e in sender.sent] == [
        EMAIL.idempotency_key,
        "booking_confirmed:2",
    ]
