from datetime import date
from typing import Any

import pytest

from app.application.dto import BookingRequest
from app.application.outbox import BOOKING_CONFIRMED, OutboxMessage
from app.application.services.bookings import BookingService
from app.application.services.outbox import OutboxRelay, default_handlers
from app.domain.entities import Room, User
from tests.fakes import FakeDatabase, FakeNotifier, FakeUnitOfWork, FixedClock


@pytest.fixture
def relay(db: FakeDatabase, notifier: FakeNotifier, clock: FixedClock) -> OutboxRelay:
    return OutboxRelay(
        FakeUnitOfWork(db), default_handlers(notifier), clock, batch_size=10, max_attempts=3
    )


async def book(service: BookingService, room: Room, user: User, start: int = 10) -> int:
    booking = await service.create(
        user.id, BookingRequest(room.id, date(2030, 1, start), date(2030, 1, start + 2))
    )
    assert booking.id is not None
    return booking.id


async def test_relay_delivers_and_marks_messages(
    relay: OutboxRelay,
    booking_service: BookingService,
    room: Room,
    user: User,
    notifier: FakeNotifier,
    db: FakeDatabase,
    clock: FixedClock,
) -> None:
    booking_id = await book(booking_service, room, user)

    result = await relay.relay_once()

    assert (result.sent, result.failed) == (1, 0)
    [sent] = notifier.sent
    assert sent.booking_id == booking_id
    assert sent.date_from == date(2030, 1, 10)  # payload is turned back into dates
    [message] = db.outbox.rows.values()
    assert message.processed_at == clock.now()
    # Nothing is sent twice.
    assert (await relay.relay_once()).sent == 0
    assert len(notifier.sent) == 1


async def test_failed_delivery_is_retried(
    relay: OutboxRelay,
    booking_service: BookingService,
    room: Room,
    user: User,
    notifier: FakeNotifier,
    db: FakeDatabase,
) -> None:
    await book(booking_service, room, user)
    notifier.fail = True

    result = await relay.relay_once()

    assert (result.sent, result.failed) == (0, 1)
    [message] = db.outbox.rows.values()
    assert message.attempts == 1
    assert message.processed_at is None
    assert "broker is down" in (message.last_error or "")

    notifier.fail = False
    assert (await relay.relay_once()).sent == 1
    assert len(notifier.sent) == 1


async def test_relay_gives_up_after_max_attempts(
    relay: OutboxRelay,
    booking_service: BookingService,
    room: Room,
    user: User,
    notifier: FakeNotifier,
    db: FakeDatabase,
) -> None:
    await book(booking_service, room, user)
    notifier.fail = True
    for _ in range(3):
        await relay.relay_once()

    notifier.fail = False
    assert (await relay.relay_once()).sent == 0  # parked for a human to look at
    [message] = db.outbox.rows.values()
    assert message.attempts == 3


async def test_one_bad_message_does_not_block_others(
    relay: OutboxRelay,
    booking_service: BookingService,
    room: Room,
    user: User,
    notifier: FakeNotifier,
    db: FakeDatabase,
    clock: FixedClock,
) -> None:
    async with FakeUnitOfWork(db) as uow:
        await uow.outbox.add(OutboxMessage("unknown_topic", {}, created_at=clock.now()))
        await uow.commit()
    await book(booking_service, room, user)

    result = await relay.relay_once()

    assert (result.sent, result.failed) == (1, 1)
    unknown = next(m for m in db.outbox.rows.values() if m.topic == "unknown_topic")
    assert "No handler" in (unknown.last_error or "")


async def test_batch_size_is_respected(
    db: FakeDatabase, notifier: FakeNotifier, clock: FixedClock
) -> None:
    async with FakeUnitOfWork(db) as uow:
        for i in range(5):
            payload: dict[str, Any] = {
                "email": f"u{i}@x.com",
                "booking_id": i,
                "room_number": "1",
                "date_from": "2030-01-01",
                "date_to": "2030-01-02",
                "total_price": 1,
            }
            await uow.outbox.add(OutboxMessage(BOOKING_CONFIRMED, payload, clock.now()))
        await uow.commit()
    relay = OutboxRelay(FakeUnitOfWork(db), default_handlers(notifier), clock, batch_size=2)

    assert (await relay.relay_once()).sent == 2
    assert [s.booking_id for s in notifier.sent] == [0, 1]  # oldest first
