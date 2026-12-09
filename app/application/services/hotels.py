from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import asdict, replace

from app.application.dto import CreateHotel, HotelFilters, UpdateHotel
from app.application.ports import Cache, UnitOfWork
from app.domain.entities import Hotel, Room
from app.domain.exceptions import AlreadyExistsError, NotFoundError, PermissionDeniedError

HOTEL_LIST_PREFIX = "hotels:list:"
HOTEL_LIST_TTL = 5 * 60
HOTEL_TTL = 10 * 60
HOTEL_ROOMS_TTL = 10 * 60


def hotel_key(hotel_id: int) -> str:
    return f"hotel:{hotel_id}"


def hotel_rooms_key(hotel_id: int) -> str:
    return f"hotel_rooms:{hotel_id}"


def hotel_list_key(filters: HotelFilters) -> str:
    return HOTEL_LIST_PREFIX + json.dumps(filters.active(), sort_keys=True)


class HotelService:
    def __init__(self, uow: UnitOfWork, cache: Cache) -> None:
        self._uow = uow
        self._cache = cache

    async def search(self, filters: HotelFilters) -> list[Hotel]:
        key = hotel_list_key(filters)
        cached = await self._cache.get(key)
        if cached is not None:
            return [Hotel(**item) for item in cached]

        async with self._uow as uow:
            hotels = list(await uow.hotels.search(filters.active()))

        await self._cache.set(key, [asdict(h) for h in hotels], HOTEL_LIST_TTL)
        return hotels

    async def list_owned(self, owner_id: int) -> Sequence[Hotel]:
        async with self._uow as uow:
            return await uow.hotels.list_by_owner(owner_id)

    async def get(self, hotel_id: int) -> Hotel:
        cached = await self._cache.get(hotel_key(hotel_id))
        if cached is not None:
            return Hotel(**cached)

        async with self._uow as uow:
            hotel = await uow.hotels.get(hotel_id)
        if hotel is None:
            raise NotFoundError("Hotel not found")

        await self._cache.set(hotel_key(hotel_id), asdict(hotel), HOTEL_TTL)
        return hotel

    async def list_rooms(self, hotel_id: int) -> list[Room]:
        cached = await self._cache.get(hotel_rooms_key(hotel_id))
        if cached is not None:
            return [Room(**item) for item in cached]

        async with self._uow as uow:
            if await uow.hotels.get(hotel_id) is None:
                raise NotFoundError("Hotel not found")
            rooms = list(await uow.rooms.list_by_hotel(hotel_id))

        await self._cache.set(
            hotel_rooms_key(hotel_id), [asdict(r) for r in rooms], HOTEL_ROOMS_TTL
        )
        return rooms

    async def create(self, owner_id: int, data: CreateHotel) -> Hotel:
        async with self._uow as uow:
            if await uow.hotels.get_by_name(data.name):
                raise AlreadyExistsError("Hotel with this name already exists")
            hotel = await uow.hotels.add(Hotel(**asdict(data), owner_id=owner_id))
            await uow.commit()

        await self._cache.delete_prefix(HOTEL_LIST_PREFIX)
        return hotel

    async def update(self, owner_id: int, hotel_id: int, data: UpdateHotel) -> Hotel:
        changes = data.changes()
        async with self._uow as uow:
            hotel = await self._get_owned(uow, hotel_id, owner_id)

            new_name: str | None = changes.get("name")
            if new_name and new_name != hotel.name and await uow.hotels.get_by_name(new_name):
                raise AlreadyExistsError("Hotel with this name already exists")

            # replace() re-runs entity validation (e.g. grade range).
            hotel = await uow.hotels.update(replace(hotel, **changes))
            await uow.commit()

        await self._invalidate(hotel_id)
        return hotel

    async def delete(self, owner_id: int, hotel_id: int) -> None:
        async with self._uow as uow:
            hotel = await self._get_owned(uow, hotel_id, owner_id)
            hotel.is_active = False
            await uow.hotels.update(hotel)
            for room in await uow.rooms.list_by_hotel(hotel_id):
                room.is_active = False
                await uow.rooms.update(room)
            await uow.commit()

        await self._invalidate(hotel_id)

    @staticmethod
    async def _get_owned(uow: UnitOfWork, hotel_id: int, owner_id: int) -> Hotel:
        hotel = await uow.hotels.get(hotel_id)
        if hotel is None:
            raise NotFoundError("Hotel not found")
        if not hotel.is_owned_by(owner_id):
            raise PermissionDeniedError("You are not the owner of this hotel")
        return hotel

    async def _invalidate(self, hotel_id: int) -> None:
        await self._cache.delete(hotel_key(hotel_id))
        await self._cache.delete(hotel_rooms_key(hotel_id))
        await self._cache.delete_prefix(HOTEL_LIST_PREFIX)
