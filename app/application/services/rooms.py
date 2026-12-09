from __future__ import annotations

from dataclasses import asdict, replace

from app.application.dto import (
    AvailabilityQuery,
    AvailableRoom,
    CreateRoom,
    Page,
    Pagination,
    UpdateRoom,
)
from app.application.ports import Cache, Clock, UnitOfWork
from app.application.services.hotels import hotel_rooms_prefix
from app.domain.entities import Room, StayPeriod
from app.domain.exceptions import NotFoundError, PermissionDeniedError


class RoomService:
    def __init__(self, uow: UnitOfWork, cache: Cache, clock: Clock) -> None:
        self._uow = uow
        self._cache = cache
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
                id=room.id,  # type: ignore[arg-type]  # persisted rooms always have an id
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
            await self._ensure_hotel_owner(uow, data.hotel_id, owner_id)
            room = await uow.rooms.add(Room(**asdict(data)))
            await uow.commit()

        await self._cache.delete_prefix(hotel_rooms_prefix(data.hotel_id))
        return room

    async def update(self, owner_id: int, room_id: int, data: UpdateRoom) -> Room:
        async with self._uow as uow:
            room = await uow.rooms.get(room_id, for_update=True)
            if room is None:
                raise NotFoundError("Room not found")
            await self._ensure_hotel_owner(uow, room.hotel_id, owner_id)
            room = await uow.rooms.update(replace(room, **data.changes()))
            await uow.commit()

        await self._cache.delete_prefix(hotel_rooms_prefix(room.hotel_id))
        return room

    async def delete(self, owner_id: int, room_id: int) -> None:
        async with self._uow as uow:
            room = await uow.rooms.get(room_id, for_update=True)
            if room is None:
                raise NotFoundError("Room not found")
            await self._ensure_hotel_owner(uow, room.hotel_id, owner_id)
            room.is_active = False
            await uow.rooms.update(room)
            await uow.commit()

        await self._cache.delete_prefix(hotel_rooms_prefix(room.hotel_id))

    @staticmethod
    async def _ensure_hotel_owner(uow: UnitOfWork, hotel_id: int, owner_id: int) -> None:
        hotel = await uow.hotels.get(hotel_id)
        if hotel is None:
            raise NotFoundError("Hotel not found")
        if not hotel.is_owned_by(owner_id):
            raise PermissionDeniedError("You are not the owner of this hotel")
