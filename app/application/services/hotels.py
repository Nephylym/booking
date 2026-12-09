from __future__ import annotations

import json
from dataclasses import asdict, replace
from typing import Any

from app.application.dto import CreateHotel, HotelFilters, Page, Pagination, UpdateHotel
from app.application.ports import Cache, UnitOfWork
from app.domain.entities import Hotel, Room
from app.domain.exceptions import AlreadyExistsError, NotFoundError, PermissionDeniedError

HOTEL_LIST_PREFIX = "hotels:list:"
HOTEL_LIST_TTL = 5 * 60
HOTEL_TTL = 10 * 60
HOTEL_ROOMS_TTL = 10 * 60


def hotel_key(hotel_id: int) -> str:
    return f"hotel:{hotel_id}"


def hotel_rooms_prefix(hotel_id: int) -> str:
    return f"hotel_rooms:{hotel_id}:"


def hotel_rooms_key(hotel_id: int, page: Pagination) -> str:
    return f"{hotel_rooms_prefix(hotel_id)}{page.limit}:{page.offset}"


def hotel_list_key(filters: HotelFilters, page: Pagination) -> str:
    params = {**filters.active(), "limit": page.limit, "offset": page.offset}
    return HOTEL_LIST_PREFIX + json.dumps(params, sort_keys=True)


def _page_to_cache(page: Page[Hotel] | Page[Room]) -> dict[str, Any]:
    return {
        "items": [asdict(item) for item in page.items],
        "total": page.total,
        "limit": page.limit,
        "offset": page.offset,
    }


class HotelService:
    def __init__(self, uow: UnitOfWork, cache: Cache) -> None:
        self._uow = uow
        self._cache = cache

    async def search(self, filters: HotelFilters, page: Pagination) -> Page[Hotel]:
        key = hotel_list_key(filters, page)
        cached = await self._cache.get(key)
        if cached is not None:
            return Page(
                items=[Hotel(**item) for item in cached["items"]],
                total=cached["total"],
                limit=cached["limit"],
                offset=cached["offset"],
            )

        async with self._uow as uow:
            result = await uow.hotels.search(filters.active(), page)

        await self._cache.set(key, _page_to_cache(result), HOTEL_LIST_TTL)
        return result

    async def list_owned(self, owner_id: int, page: Pagination) -> Page[Hotel]:
        async with self._uow as uow:
            return await uow.hotels.list_by_owner(owner_id, page)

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

    async def list_rooms(self, hotel_id: int, page: Pagination) -> Page[Room]:
        key = hotel_rooms_key(hotel_id, page)
        cached = await self._cache.get(key)
        if cached is not None:
            return Page(
                items=[Room(**item) for item in cached["items"]],
                total=cached["total"],
                limit=cached["limit"],
                offset=cached["offset"],
            )

        async with self._uow as uow:
            if await uow.hotels.get(hotel_id) is None:
                raise NotFoundError("Hotel not found")
            result = await uow.rooms.list_by_hotel(hotel_id, page)

        await self._cache.set(key, _page_to_cache(result), HOTEL_ROOMS_TTL)
        return result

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
            await uow.rooms.deactivate_by_hotel(hotel_id)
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
        await self._cache.delete_prefix(hotel_rooms_prefix(hotel_id))
        await self._cache.delete_prefix(HOTEL_LIST_PREFIX)
