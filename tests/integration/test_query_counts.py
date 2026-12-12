"""N+1 guards: the number of SQL statements must not grow with the data.

Each test runs the same operation over a small and a larger data set and
checks that both issue the same, small number of statements.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine

from app.application.dto import AvailabilityQuery, HotelFilters, Pagination
from app.application.outbox import OutboxMessage
from app.application.services.catalog import HotelCatalogQueries
from app.application.services.outbox import OutboxRelay
from app.domain.entities import Booking, Hotel, Room, User
from app.infrastructure.db.uow import SqlUnitOfWork
from tests.fakes import FixedClock

UowFactory = Callable[[], SqlUnitOfWork]
PAGE = Pagination(limit=100)
SMALL, LARGE = 1, 25


@dataclass
class QueryCounter:
    statements: list[str] = field(default_factory=list)

    def reset(self) -> None:
        self.statements.clear()

    @property
    def count(self) -> int:
        return len(self.statements)

    def kinds(self) -> list[str]:
        return [s.split(maxsplit=1)[0].upper() for s in self.statements]


@pytest.fixture
def queries(engine: AsyncEngine) -> Iterator[QueryCounter]:
    counter = QueryCounter()

    def record(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        counter.statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    yield counter
    event.remove(engine.sync_engine, "before_cursor_execute", record)


async def seed(uow_factory: UowFactory, hotels: int) -> int:
    """`hotels` hotels in Kyiv, each with one room and one booking. Returns the owner id."""
    async with uow_factory() as uow:
        owner = await uow.users.add(User("O", "W", "", "owner@example.com", "h"))
        owner_id = owner.require_id()
        for i in range(hotels):
            hotel = await uow.hotels.add(
                Hotel(f"H{i}", "UA", "Kyiv", "addr", 4, False, False, owner_id=owner_id)
            )
            room = await uow.rooms.add(
                Room(hotel_id=hotel.require_id(), room_number="1", adults=2, bed="d", price=10)
            )
            start = date(2030, 1, 1) + timedelta(days=3 * i)
            await uow.bookings.add(
                Booking(room.require_id(), owner_id, start, start + timedelta(days=1), 1, 10)
            )
        await uow.commit()
    return owner_id


async def count_for(
    uow_factory: UowFactory,
    queries: QueryCounter,
    hotels: int,
    operation: Callable[[UowFactory, int], Any],
) -> int:
    owner_id = await seed(uow_factory, hotels)
    queries.reset()
    await operation(uow_factory, owner_id)
    return queries.count


LIST_OPERATIONS: dict[str, Callable[[UowFactory, int], Any]] = {
    "GET /hotels": lambda f, _: HotelCatalogQueries(f()).search(HotelFilters(city="Kyiv"), PAGE),
    "GET /hotels/my": lambda f, owner: HotelCatalogQueries(f()).list_owned(owner, PAGE),
    "GET /hotels/{id}/rooms": lambda f, _: HotelCatalogQueries(f()).list_rooms(1, PAGE),
    "GET /rooms/available": lambda f, _: _available(f),
    "GET /bookings/my": lambda f, owner: _my_bookings(f, owner),
}


async def _available(uow_factory: UowFactory) -> None:
    async with uow_factory() as uow:
        await uow.rooms.search_available(
            AvailabilityQuery(date(2031, 1, 1), date(2031, 1, 2), city="Kyiv"), PAGE
        )


async def _my_bookings(uow_factory: UowFactory, owner_id: int) -> None:
    async with uow_factory() as uow:
        await uow.bookings.list_by_user(owner_id, PAGE)


@pytest.mark.parametrize("name", list(LIST_OPERATIONS))
async def test_lists_use_a_constant_number_of_queries(
    name: str,
    sql_uow_factory: UowFactory,
    queries: QueryCounter,
    engine: AsyncEngine,
) -> None:
    operation = LIST_OPERATIONS[name]
    small = await count_for(sql_uow_factory, queries, SMALL, operation)

    await _truncate(engine)
    large = await count_for(sql_uow_factory, queries, LARGE, operation)

    assert small == large, f"{name}: {small} queries for {SMALL} rows, {large} for {LARGE}"
    assert large <= 3, f"{name} uses {large} queries"


async def test_update_is_a_single_statement(
    sql_uow_factory: UowFactory, queries: QueryCounter
) -> None:
    async with sql_uow_factory() as uow:
        user = await uow.users.add(User("A", "B", "", "a@example.com", "h"))
        queries.reset()
        await uow.users.update(user.charge(100))
        assert queries.kinds() == ["UPDATE"]  # no SELECT before it
        assert (await uow.users.get(user.require_id())).points == user.points - 100


@pytest.mark.parametrize("batch", [SMALL, LARGE])
async def test_outbox_relay_writes_a_batch_at_once(
    batch: int, sql_uow_factory: UowFactory, queries: QueryCounter
) -> None:
    async with sql_uow_factory() as uow:
        for i in range(batch):
            await uow.outbox.add(OutboxMessage("ping", {"n": i}, datetime.now(UTC)))
        await uow.commit()

    async def handler(_payload: dict[str, Any]) -> None:
        return None

    queries.reset()
    result = await OutboxRelay(sql_uow_factory(), {"ping": handler}, FixedClock()).relay_once()

    assert result.sent == batch
    assert queries.kinds() == ["SELECT", "UPDATE"]


async def _truncate(engine: AsyncEngine) -> None:
    from sqlalchemy import text

    from tests.integration.conftest import TABLES

    async with engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
