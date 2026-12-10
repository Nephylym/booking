import asyncio
from collections.abc import Callable
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.application.dto import AvailabilityQuery, Pagination
from app.domain.entities import Booking, Hotel, Room, StayPeriod, User
from app.domain.exceptions import AlreadyExistsError, RoomUnavailableError, ValidationError
from app.infrastructure.db.errors import to_domain_error
from app.infrastructure.db.uow import SqlUnitOfWork

UowFactory = Callable[[], SqlUnitOfWork]
PAGE = Pagination()


def new_user(email: str = "a@example.com") -> User:
    return User("A", "B", "", email, "hash")


def new_hotel(owner_id: int, name: str = "Grand", city: str = "Kyiv", grade: int = 5) -> Hotel:
    return Hotel(name, "Ukraine", city, "Street 1", grade, True, False, owner_id=owner_id)


def new_room(hotel_id: int, number: str = "101", price: int = 100, **kwargs: int) -> Room:
    return Room(
        hotel_id=hotel_id, room_number=number, bed="double", price=price, **{"adults": 2, **kwargs}
    )


async def seed(uow_factory: UowFactory) -> tuple[User, Hotel, Room]:
    async with uow_factory() as uow:
        user = await uow.users.add(new_user())
        hotel = await uow.hotels.add(new_hotel(user.id))
        room = await uow.rooms.add(new_room(hotel.id))
        await uow.commit()
    return user, hotel, room


async def test_entities_round_trip(sql_uow_factory: UowFactory) -> None:
    user, hotel, room = await seed(sql_uow_factory)

    async with sql_uow_factory() as uow:
        assert await uow.users.get(user.id) == user
        assert await uow.users.get_by_email("a@example.com") == user
        assert await uow.hotels.get(hotel.id) == hotel
        assert await uow.hotels.get_by_name("Grand") == hotel
        assert await uow.rooms.get(room.id) == room


async def test_changes_without_commit_are_rolled_back(sql_uow_factory: UowFactory) -> None:
    async with sql_uow_factory() as uow:
        await uow.users.add(new_user())

    async with sql_uow_factory() as uow:
        assert await uow.users.get_by_email("a@example.com") is None


async def test_unique_email_violation_maps_to_domain_error(sql_uow_factory: UowFactory) -> None:
    await seed(sql_uow_factory)
    async with sql_uow_factory() as uow:
        with pytest.raises(AlreadyExistsError):
            await uow.users.add(new_user())


async def test_hotel_search_filters_and_paginates(sql_uow_factory: UowFactory) -> None:
    async with sql_uow_factory() as uow:
        owner = await uow.users.add(new_user())
        for i in range(5):
            await uow.hotels.add(new_hotel(owner.id, f"Kyiv {i}", city="Kyiv", grade=4))
        await uow.hotels.add(new_hotel(owner.id, "Lviv", city="Lviv", grade=3))
        await uow.commit()

    async with sql_uow_factory() as uow:
        kyiv = await uow.hotels.search({"city": "Kyiv"}, Pagination(limit=2, offset=2))
        lviv = await uow.hotels.search({"city": "Lviv", "grade": 3}, PAGE)
        mine = await uow.hotels.list_by_owner(owner.id, Pagination(limit=4))

    assert kyiv.total == 5
    assert [h.name for h in kyiv.items] == ["Kyiv 2", "Kyiv 3"]
    assert [h.name for h in lviv.items] == ["Lviv"]
    assert (mine.total, len(mine.items)) == (6, 4)


async def test_unknown_filter_is_rejected(sql_uow_factory: UowFactory) -> None:
    async with sql_uow_factory() as uow:
        with pytest.raises(ValueError, match="Unsupported"):
            await uow.hotels.search({"owner_id": 1}, PAGE)


async def test_soft_deleted_rows_are_hidden(sql_uow_factory: UowFactory) -> None:
    _, hotel, room = await seed(sql_uow_factory)

    async with sql_uow_factory() as uow:
        await uow.hotels.update(hotel.deactivate())
        await uow.rooms.deactivate_by_hotel(hotel.id)
        await uow.commit()

    async with sql_uow_factory() as uow:
        assert await uow.hotels.get(hotel.id) is None
        assert await uow.rooms.get(room.id) is None
        assert (await uow.hotels.search({}, PAGE)).total == 0
        assert (await uow.rooms.list_by_hotel(hotel.id, PAGE)).total == 0
        # The name stays reserved.
        assert await uow.hotels.get_by_name("Grand") is not None


async def test_bookings_overlap_and_listing(sql_uow_factory: UowFactory) -> None:
    user, _, room = await seed(sql_uow_factory)
    async with sql_uow_factory() as uow:
        for start in (14, 10, 20):
            await uow.bookings.add(
                Booking(room.id, user.id, date(2030, 1, start), date(2030, 1, start + 2), 2, 200)
            )
        cancelled = await uow.bookings.add(
            Booking(room.id, user.id, date(2030, 2, 1), date(2030, 2, 5), 4, 400, is_active=False)
        )
        await uow.commit()

    async with sql_uow_factory() as uow:
        page = await uow.bookings.list_by_user(user.id, Pagination(limit=2))
        overlap = await uow.bookings.has_overlap(
            room.id, StayPeriod(date(2030, 1, 11), date(2030, 1, 13))
        )
        back_to_back = await uow.bookings.has_overlap(
            room.id, StayPeriod(date(2030, 1, 12), date(2030, 1, 14))
        )
        over_cancelled = await uow.bookings.has_overlap(
            room.id, StayPeriod(date(2030, 2, 2), date(2030, 2, 3))
        )
        assert await uow.bookings.get(cancelled.id) is None

    assert page.total == 3
    assert [b.date_from.day for b in page.items] == [10, 14]
    assert overlap is True
    assert back_to_back is False
    assert over_cancelled is False


async def test_search_available_rooms(sql_uow_factory: UowFactory) -> None:
    user, hotel, room = await seed(sql_uow_factory)
    async with sql_uow_factory() as uow:
        lviv = await uow.hotels.add(new_hotel(user.id, "Lviv Inn", city="Lviv"))
        family = await uow.rooms.add(new_room(lviv.id, "1", price=80, children=2))
        booked = await uow.rooms.add(new_room(hotel.id, "102", price=120))
        await uow.bookings.add(
            Booking(booked.id, user.id, date(2030, 1, 11), date(2030, 1, 12), 1, 120)
        )
        await uow.commit()

    def query(**kwargs: object) -> AvailabilityQuery:
        return AvailabilityQuery(date(2030, 1, 10), date(2030, 1, 13), **kwargs)

    async with sql_uow_factory() as uow:
        everything = await uow.rooms.search_available(query(), PAGE)
        later = await uow.rooms.search_available(
            AvailabilityQuery(date(2030, 1, 12), date(2030, 1, 14)), PAGE
        )
        kyiv = await uow.rooms.search_available(query(city="Kyiv"), PAGE)
        kids = await uow.rooms.search_available(query(children=1), PAGE)
        priced = await uow.rooms.search_available(query(min_price=90, max_price=150), PAGE)
        by_hotel = await uow.rooms.search_available(query(hotel_id=lviv.id), PAGE)
        too_many = await uow.rooms.search_available(query(adults=3), PAGE)
        paged = await uow.rooms.search_available(query(), Pagination(limit=1, offset=1))

    assert [r.id for r in everything.items] == [family.id, room.id]  # cheapest first
    assert [r.id for r in later.items] == [family.id, room.id, booked.id]
    assert [r.id for r in kyiv.items] == [room.id]
    assert [r.id for r in kids.items] == [family.id]
    assert [r.id for r in priced.items] == [room.id]
    assert [r.id for r in by_hotel.items] == [family.id]
    assert too_many.total == 0
    assert (paged.total, [r.id for r in paged.items]) == (2, [room.id])


# ---------- constraints enforced by PostgreSQL itself ----------


async def test_database_refuses_overlapping_bookings(sql_uow_factory: UowFactory) -> None:
    """Even code that skips the overlap check cannot double-book a room."""
    user, _, room = await seed(sql_uow_factory)
    async with sql_uow_factory() as uow:
        await uow.bookings.add(
            Booking(room.id, user.id, date(2030, 1, 10), date(2030, 1, 13), 3, 0)
        )
        await uow.commit()

    async with sql_uow_factory() as uow:
        with pytest.raises(RoomUnavailableError):
            await uow.bookings.add(
                Booking(room.id, user.id, date(2030, 1, 12), date(2030, 1, 14), 2, 0)
            )

    # Back-to-back stays and cancelled bookings do not count as overlaps.
    async with sql_uow_factory() as uow:
        await uow.bookings.add(
            Booking(room.id, user.id, date(2030, 1, 13), date(2030, 1, 15), 2, 0)
        )
        await uow.bookings.add(
            Booking(room.id, user.id, date(2030, 1, 10), date(2030, 1, 12), 2, 0, is_active=False)
        )
        await uow.commit()


async def test_concurrent_inserts_without_row_lock(sql_uow_factory: UowFactory) -> None:
    """Two transactions insert the same dates at once: the constraint lets one win."""
    user, _, room = await seed(sql_uow_factory)

    async def insert() -> str:
        try:
            async with sql_uow_factory() as uow:
                await uow.bookings.add(
                    Booking(room.id, user.id, date(2030, 3, 1), date(2030, 3, 4), 3, 0)
                )
                await asyncio.sleep(0.05)  # keep both transactions open at once
                await uow.commit()
            return "saved"
        except RoomUnavailableError:
            return "refused"

    assert sorted(await asyncio.gather(insert(), insert())) == ["refused", "saved"]


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("UPDATE users SET points = -1", ValidationError),
        ("UPDATE hotels SET grade = 6", ValidationError),
        ("UPDATE rooms SET price = -5", ValidationError),
        (
            "INSERT INTO users (name, surname, patronymic, email, hashed_password, is_superuser,"
            " points) VALUES ('a', 'b', '', 'a@example.com', 'h', false, 0)",
            AlreadyExistsError,
        ),
    ],
)
async def test_check_constraints(
    sql_uow_factory: UowFactory,
    engine: AsyncEngine,
    statement: str,
    expected: type[Exception],
) -> None:
    await seed(sql_uow_factory)
    with pytest.raises(IntegrityError) as error:
        async with engine.begin() as connection:
            await connection.execute(text(statement))
    assert isinstance(to_domain_error(error.value), expected)
