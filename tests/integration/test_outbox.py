import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.application.outbox import OutboxMessage
from app.application.services.outbox import OutboxRelay
from app.infrastructure.db.uow import SqlUnitOfWork
from tests.fakes import FixedClock

UowFactory = Callable[[], SqlUnitOfWork]
NOW = datetime(2030, 1, 1, 12, tzinfo=UTC)


async def add_messages(uow_factory: UowFactory, count: int) -> None:
    async with uow_factory() as uow:
        for i in range(count):
            await uow.outbox.add(OutboxMessage("ping", {"n": i}, created_at=NOW))
        await uow.commit()


async def test_round_trip_and_pending_filter(sql_uow_factory: UowFactory) -> None:
    await add_messages(sql_uow_factory, 3)
    async with sql_uow_factory() as uow:
        first, second, third = await uow.outbox.fetch_pending(limit=10, max_attempts=5)
        assert first.payload == {"n": 0}
        assert first.created_at == NOW
        await uow.outbox.update(first.mark_delivered(NOW))
        exhausted = second
        for _ in range(5):
            exhausted = exhausted.mark_failed("boom")
        await uow.outbox.update(exhausted)
        await uow.commit()

    async with sql_uow_factory() as uow:
        pending = await uow.outbox.fetch_pending(limit=10, max_attempts=5)
    assert [m.id for m in pending] == [third.id]


async def test_concurrent_relays_deliver_each_message_once(sql_uow_factory: UowFactory) -> None:
    """SKIP LOCKED lets several relays work in parallel without double sends."""
    await add_messages(sql_uow_factory, 20)
    delivered: list[int] = []

    async def slow_handler(payload: dict[str, Any]) -> None:
        await asyncio.sleep(0.01)
        delivered.append(payload["n"])

    relays = [
        OutboxRelay(sql_uow_factory(), {"ping": slow_handler}, FixedClock(), batch_size=5)
        for _ in range(4)
    ]
    for _ in range(3):
        await asyncio.gather(*(relay.relay_once() for relay in relays))

    assert sorted(delivered) == list(range(20))
