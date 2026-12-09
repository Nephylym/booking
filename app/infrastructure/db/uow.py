from __future__ import annotations

from types import TracebackType
from typing import Self

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel.ext.asyncio.session import AsyncSession

from app.application.ports import (
    BookingRepository,
    HotelRepository,
    OutboxRepository,
    RoomRepository,
    UserRepository,
)
from app.domain.exceptions import AlreadyExistsError
from app.infrastructure.db.repositories import (
    SqlBookingRepository,
    SqlHotelRepository,
    SqlOutboxRepository,
    SqlRoomRepository,
    SqlUserRepository,
)


class SqlUnitOfWork:
    """Opens a new session per `async with` block. Uncommitted work is rolled back."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._session: AsyncSession | None = None

    async def __aenter__(self) -> Self:
        self._session = self._session_factory()
        self.users: UserRepository = SqlUserRepository(self._session)
        self.hotels: HotelRepository = SqlHotelRepository(self._session)
        self.rooms: RoomRepository = SqlRoomRepository(self._session)
        self.bookings: BookingRepository = SqlBookingRepository(self._session)
        self.outbox: OutboxRepository = SqlOutboxRepository(self._session)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        assert self._session is not None
        try:
            await self._session.rollback()
        finally:
            await self._session.close()
            self._session = None

    async def commit(self) -> None:
        assert self._session is not None
        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise AlreadyExistsError("Record conflicts with existing data") from exc

    async def rollback(self) -> None:
        assert self._session is not None
        await self._session.rollback()
