from __future__ import annotations

from app.application.dto import (
    AvailabilityQuery,
    AvailableRoom,
    CreateRoom,
    Page,
    Pagination,
    UpdateRoom,
)
from app.application.ports import CatalogInvalidator, CatalogUnitOfWork, Clock
from app.application.services.hotels import get_owned_hotel
from app.domain.entities import Room, StayPeriod
from app.domain.exceptions import NotFoundError


class RoomService:
    def __init__(
        self, uow: CatalogUnitOfWork, invalidator: CatalogInvalidator, clock: Clock
    ) -> None:
        self._uow = uow
        self._invalidator = invalidator
        self._clock = clock

    async def search_available(
        self, query: AvailabilityQuery, page: Pagination
    ) -> Page[AvailableRoom]:
        """Rooms that fit the guests and are free for every night of the stay."""
        period = StayPeriod(query.date_from, query.date_to)
        period.ensure_not_in_past(self._clock.today())

        async with self._uow as uow:
            rooms = await uow.rooms.search_available(query, page)

        items = [
            AvailableRoom(
                id=room.require_id(),
                hotel_id=room.hotel_id,
                room_number=room.room_number,
                adults=room.adults,
                children=room.children,
                bed=room.bed,
                price=room.price,
                total_days=period.nights,
                total_price=room.price_for(period),
            )
            for room in rooms.items
        ]
        return Page(items=items, total=rooms.total, limit=rooms.limit, offset=rooms.offset)

    async def get(self, room_id: int) -> Room:
        async with self._uow as uow:
            room = await uow.rooms.get(room_id)
        if room is None:
            raise NotFoundError("Room not found")
        return room

    async def create(self, owner_id: int, data: CreateRoom) -> Room:
        async with self._uow as uow:
            await get_owned_hotel(uow, data.hotel_id, owner_id)
            room = await uow.rooms.add(
                Room(
                    hotel_id=data.hotel_id,
                    room_number=data.room_number,
                    adults=data.adults,
                    children=data.children,
                    bed=data.bed,
                    price=data.price,
                )
            )
            await uow.commit()

        await self._invalidator.rooms_changed(data.hotel_id)
        return room

    async def update(self, owner_id: int, room_id: int, data: UpdateRoom) -> Room:
        async with self._uow as uow:
            room = await self._get_owned(uow, room_id, owner_id)
            updated = await uow.rooms.update(room.with_details(**data.changes()))
            await uow.commit()

        await self._invalidator.rooms_changed(updated.hotel_id)
        return updated

    async def delete(self, owner_id: int, room_id: int) -> None:
        async with self._uow as uow:
            room = await self._get_owned(uow, room_id, owner_id)
            await uow.rooms.update(room.deactivate())
            await uow.commit()

        await self._invalidator.rooms_changed(room.hotel_id)

    @staticmethod
    async def _get_owned(uow: CatalogUnitOfWork, room_id: int, owner_id: int) -> Room:
        room = await uow.rooms.get(room_id, for_update=True)
        if room is None:
            raise NotFoundError("Room not found")
        await get_owned_hotel(uow, room.hotel_id, owner_id)
        return room
