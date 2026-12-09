"""SQL implementations of the repository ports.

Repositories translate between table rows and domain entities. Soft-deleted rows
(`is_active = False`) are never returned.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import SQLModel, col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.domain.entities import Booking, Hotel, Room, StayPeriod, User
from app.domain.exceptions import AlreadyExistsError
from app.infrastructure.db.tables import BookingTable, HotelTable, RoomTable, UserTable

HOTEL_FILTER_FIELDS = {"country", "city", "grade", "restaurant", "gym"}


async def _save[RowT: SQLModel](
    session: AsyncSession, row_type: type[RowT], data: dict[str, Any]
) -> RowT:
    """Insert a new row or update an existing one, then flush to get the id."""
    row_id = data.get("id")
    row = await session.get(row_type, row_id) if row_id is not None else None
    if row is None:
        row = row_type(**data)
    else:
        row.sqlmodel_update(data)
    session.add(row)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise AlreadyExistsError("Record conflicts with existing data") from exc
    return row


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
        return self._to_entity(await _save(self._session, UserTable, asdict(user)))

    async def update(self, user: User) -> User:
        return await self.add(user)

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
        return self._to_entity(await _save(self._session, HotelTable, asdict(hotel)))

    async def update(self, hotel: Hotel) -> Hotel:
        return await self.add(hotel)

    async def get(self, hotel_id: int) -> Hotel | None:
        query = select(HotelTable).where(HotelTable.id == hotel_id, col(HotelTable.is_active))
        row = (await self._session.exec(query)).first()
        return self._to_entity(row) if row else None

    async def get_by_name(self, name: str) -> Hotel | None:
        # Names are unique across all rows, including soft-deleted ones.
        query = select(HotelTable).where(HotelTable.name == name)
        row = (await self._session.exec(query)).first()
        return self._to_entity(row) if row else None

    async def search(self, filters: dict[str, Any]) -> Sequence[Hotel]:
        query = select(HotelTable).where(col(HotelTable.is_active))
        for key, value in filters.items():
            if key not in HOTEL_FILTER_FIELDS:
                raise ValueError(f"Unsupported hotel filter: {key}")
            query = query.where(getattr(HotelTable, key) == value)
        rows = (await self._session.exec(query.order_by(col(HotelTable.id)))).all()
        return [self._to_entity(row) for row in rows]

    async def list_by_owner(self, owner_id: int) -> Sequence[Hotel]:
        query = (
            select(HotelTable)
            .where(HotelTable.owner_id == owner_id, col(HotelTable.is_active))
            .order_by(col(HotelTable.id))
        )
        rows = (await self._session.exec(query)).all()
        return [self._to_entity(row) for row in rows]


class SqlRoomRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_entity(row: RoomTable) -> Room:
        return Room(**row.model_dump())

    async def add(self, room: Room) -> Room:
        return self._to_entity(await _save(self._session, RoomTable, asdict(room)))

    async def update(self, room: Room) -> Room:
        return await self.add(room)

    async def get(self, room_id: int, *, for_update: bool = False) -> Room | None:
        query = select(RoomTable).where(RoomTable.id == room_id, col(RoomTable.is_active))
        if for_update:
            query = query.with_for_update()
        row = (await self._session.exec(query)).first()
        return self._to_entity(row) if row else None

    async def list_by_hotel(self, hotel_id: int) -> Sequence[Room]:
        query = (
            select(RoomTable)
            .where(RoomTable.hotel_id == hotel_id, col(RoomTable.is_active))
            .order_by(col(RoomTable.id))
        )
        rows = (await self._session.exec(query)).all()
        return [self._to_entity(row) for row in rows]


class SqlBookingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _to_entity(row: BookingTable) -> Booking:
        return Booking(**row.model_dump())

    async def add(self, booking: Booking) -> Booking:
        return self._to_entity(await _save(self._session, BookingTable, asdict(booking)))

    async def update(self, booking: Booking) -> Booking:
        return await self.add(booking)

    async def get(self, booking_id: int, *, for_update: bool = False) -> Booking | None:
        query = select(BookingTable).where(
            BookingTable.id == booking_id, col(BookingTable.is_active)
        )
        if for_update:
            query = query.with_for_update()
        row = (await self._session.exec(query)).first()
        return self._to_entity(row) if row else None

    async def list_by_user(self, user_id: int) -> Sequence[Booking]:
        query = (
            select(BookingTable)
            .where(BookingTable.user_id == user_id, col(BookingTable.is_active))
            .order_by(col(BookingTable.date_from))
        )
        rows = (await self._session.exec(query)).all()
        return [self._to_entity(row) for row in rows]

    async def has_overlap(self, room_id: int, period: StayPeriod) -> bool:
        query = select(BookingTable.id).where(
            BookingTable.room_id == room_id,
            col(BookingTable.is_active),
            BookingTable.date_from < period.date_to,
            BookingTable.date_to > period.date_from,
        )
        return (await self._session.exec(query.limit(1))).first() is not None
