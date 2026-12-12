"""SQL implementations of the repository ports.

Repositories translate between table rows and domain entities. Soft-deleted rows
(`is_active = False`) are never returned.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import asdict
from typing import Any

from sqlalchemy import exists, func, inspect, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import SQLModel, col, select
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlmodel.sql.expression import SelectOfScalar

from app.application.dto import AvailabilityQuery, Page, Pagination
from app.application.outbox import OutboxMessage
from app.domain.entities import Booking, Hotel, Room, StayPeriod, User
from app.domain.exceptions import NotFoundError
from app.infrastructure.db.errors import to_domain_error
from app.infrastructure.db.tables import (
    BookingTable,
    HotelTable,
    OutboxTable,
    RoomTable,
    UserTable,
)

HOTEL_FILTER_FIELDS = {"country", "city", "grade", "restaurant", "gym"}


async def _insert[RowT: SQLModel](
    session: AsyncSession, row_type: type[RowT], data: dict[str, Any]
) -> RowT:
    """Insert a new row and flush, so the database assigns its id."""
    row = row_type(**{k: v for k, v in data.items() if k != "id"})
    session.add(row)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise to_domain_error(exc) from exc
    return row


async def _update(session: AsyncSession, row_type: type[SQLModel], data: dict[str, Any]) -> None:
    """Write an existing row in one UPDATE by primary key, with no SELECT first.

    It is an ORM-enabled UPDATE, so rows already loaded in this session are
    synchronised and later reads in the same transaction see the new values.
    """
    row_id = data.get("id")
    if row_id is None:
        raise ValueError(f"Cannot update a {row_type.__name__} without an id")
    values = {k: v for k, v in data.items() if k != "id"}
    primary_key = inspect(row_type).primary_key[0]
    statement = update(row_type).where(primary_key == row_id).values(**values)
    try:
        result = await session.exec(statement)
    except IntegrityError as exc:
        raise to_domain_error(exc) from exc
    if result.rowcount == 0:
        raise NotFoundError(f"{row_type.__name__} {row_id} does not exist")


async def _paginate[RowT: SQLModel, EntityT](
    session: AsyncSession,
    query: SelectOfScalar[RowT],
    page: Pagination,
    to_entity: Callable[[RowT], EntityT],
) -> Page[EntityT]:
    """Run `query` for one page and count all matching rows."""
    total = (await session.exec(select(func.count()).select_from(query.subquery()))).one()
    rows = (await session.exec(query.limit(page.limit).offset(page.offset))).all()
    return Page.of([to_entity(row) for row in rows], total, page)


class SqlUserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_entity(row: UserTable) -> User:
        return User(
            id=row.id,
            name=row.name,
            surname=row.surname,
            patronymic=row.patronymic,
            email=row.email,
            hashed_password=row.hashed_password,
            is_superuser=row.is_superuser,
            points=row.points,
        )

    async def add(self, user: User) -> User:
        return self._to_entity(await _insert(self._session, UserTable, asdict(user)))

    async def update(self, user: User) -> User:
        await _update(self._session, UserTable, asdict(user))
        return user

    async def get(self, user_id: int, *, for_update: bool = False) -> User | None:
        query = select(UserTable).where(UserTable.id == user_id)
        if for_update:
            query = query.with_for_update()
        row = (await self._session.exec(query)).first()
        return self._to_entity(row) if row else None

    async def get_by_email(self, email: str) -> User | None:
        query = select(UserTable).where(UserTable.email == email)
        row = (await self._session.exec(query)).first()
        return self._to_entity(row) if row else None


class SqlHotelRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_entity(row: HotelTable) -> Hotel:
        return Hotel(**row.model_dump())

    async def add(self, hotel: Hotel) -> Hotel:
        return self._to_entity(await _insert(self._session, HotelTable, asdict(hotel)))

    async def update(self, hotel: Hotel) -> Hotel:
        await _update(self._session, HotelTable, asdict(hotel))
        return hotel

    async def get(self, hotel_id: int) -> Hotel | None:
        query = select(HotelTable).where(HotelTable.id == hotel_id, col(HotelTable.is_active))
        row = (await self._session.exec(query)).first()
        return self._to_entity(row) if row else None

    async def get_by_name(self, name: str) -> Hotel | None:
        # Names are unique across all rows, including soft-deleted ones.
        query = select(HotelTable).where(HotelTable.name == name)
        row = (await self._session.exec(query)).first()
        return self._to_entity(row) if row else None

    async def search(self, filters: dict[str, Any], page: Pagination) -> Page[Hotel]:
        query = select(HotelTable).where(col(HotelTable.is_active))
        for key, value in filters.items():
            if key not in HOTEL_FILTER_FIELDS:
                raise ValueError(f"Unsupported hotel filter: {key}")
            query = query.where(getattr(HotelTable, key) == value)
        query = query.order_by(col(HotelTable.id))
        return await _paginate(self._session, query, page, self._to_entity)

    async def list_by_owner(self, owner_id: int, page: Pagination) -> Page[Hotel]:
        query = (
            select(HotelTable)
            .where(HotelTable.owner_id == owner_id, col(HotelTable.is_active))
            .order_by(col(HotelTable.id))
        )
        return await _paginate(self._session, query, page, self._to_entity)


class SqlRoomRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_entity(row: RoomTable) -> Room:
        return Room(**row.model_dump())

    async def add(self, room: Room) -> Room:
        return self._to_entity(await _insert(self._session, RoomTable, asdict(room)))

    async def update(self, room: Room) -> Room:
        await _update(self._session, RoomTable, asdict(room))
        return room

    async def get(self, room_id: int, *, for_update: bool = False) -> Room | None:
        query = select(RoomTable).where(RoomTable.id == room_id, col(RoomTable.is_active))
        if for_update:
            query = query.with_for_update()
        row = (await self._session.exec(query)).first()
        return self._to_entity(row) if row else None

    async def list_by_hotel(self, hotel_id: int, page: Pagination) -> Page[Room]:
        query = (
            select(RoomTable)
            .where(RoomTable.hotel_id == hotel_id, col(RoomTable.is_active))
            .order_by(col(RoomTable.id))
        )
        return await _paginate(self._session, query, page, self._to_entity)

    async def deactivate_by_hotel(self, hotel_id: int) -> None:
        await self._session.exec(
            update(RoomTable).where(col(RoomTable.hotel_id) == hotel_id).values(is_active=False)
        )

    async def search_available(self, query: AvailabilityQuery, page: Pagination) -> Page[Room]:
        overlapping_booking = exists().where(
            col(BookingTable.room_id) == RoomTable.id,
            col(BookingTable.is_active),
            col(BookingTable.date_from) < query.date_to,
            col(BookingTable.date_to) > query.date_from,
        )
        statement = (
            select(RoomTable)
            .join(HotelTable, col(HotelTable.id) == col(RoomTable.hotel_id))
            .where(
                col(RoomTable.is_active),
                col(HotelTable.is_active),
                col(RoomTable.adults) >= query.adults,
                col(RoomTable.children) >= query.children,
                ~overlapping_booking,
            )
        )
        if query.country is not None:
            statement = statement.where(HotelTable.country == query.country)
        if query.city is not None:
            statement = statement.where(HotelTable.city == query.city)
        if query.hotel_id is not None:
            statement = statement.where(RoomTable.hotel_id == query.hotel_id)
        if query.min_price is not None:
            statement = statement.where(col(RoomTable.price) >= query.min_price)
        if query.max_price is not None:
            statement = statement.where(col(RoomTable.price) <= query.max_price)
        statement = statement.order_by(col(RoomTable.price), col(RoomTable.id))
        return await _paginate(self._session, statement, page, self._to_entity)


class SqlBookingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_entity(row: BookingTable) -> Booking:
        return Booking(**row.model_dump())

    async def add(self, booking: Booking) -> Booking:
        return self._to_entity(await _insert(self._session, BookingTable, asdict(booking)))

    async def update(self, booking: Booking) -> Booking:
        await _update(self._session, BookingTable, asdict(booking))
        return booking

    async def get(self, booking_id: int, *, for_update: bool = False) -> Booking | None:
        query = select(BookingTable).where(
            BookingTable.id == booking_id, col(BookingTable.is_active)
        )
        if for_update:
            query = query.with_for_update()
        row = (await self._session.exec(query)).first()
        return self._to_entity(row) if row else None

    async def list_by_user(self, user_id: int, page: Pagination) -> Page[Booking]:
        query = (
            select(BookingTable)
            .where(BookingTable.user_id == user_id, col(BookingTable.is_active))
            .order_by(col(BookingTable.date_from), col(BookingTable.id))
        )
        return await _paginate(self._session, query, page, self._to_entity)

    async def has_overlap(self, room_id: int, period: StayPeriod) -> bool:
        query = select(BookingTable.id).where(
            BookingTable.room_id == room_id,
            col(BookingTable.is_active),
            BookingTable.date_from < period.date_to,
            BookingTable.date_to > period.date_from,
        )
        return (await self._session.exec(query.limit(1))).first() is not None


class SqlOutboxRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_message(row: OutboxTable) -> OutboxMessage:
        return OutboxMessage(**row.model_dump())

    async def add(self, message: OutboxMessage) -> OutboxMessage:
        return self._to_message(await _insert(self._session, OutboxTable, asdict(message)))

    async def update(self, message: OutboxMessage) -> OutboxMessage:
        await _update(self._session, OutboxTable, asdict(message))
        return message

    async def update_many(self, messages: Sequence[OutboxMessage]) -> None:
        """Write a whole batch in one round trip (bulk UPDATE by primary key)."""
        if not messages:
            return
        rows = [
            {
                "id": m.id,
                "attempts": m.attempts,
                "last_error": m.last_error,
                "processed_at": m.processed_at,
            }
            for m in messages
        ]
        await self._session.exec(update(OutboxTable), params=rows)

    async def fetch_pending(self, limit: int, max_attempts: int) -> list[OutboxMessage]:
        query = (
            select(OutboxTable)
            .where(col(OutboxTable.processed_at).is_(None), OutboxTable.attempts < max_attempts)
            .order_by(col(OutboxTable.id))
            .limit(limit)
            # Several relays can run at once; each takes rows the others have not locked.
            .with_for_update(skip_locked=True)
        )
        rows = (await self._session.exec(query)).all()
        return [self._to_message(row) for row in rows]
