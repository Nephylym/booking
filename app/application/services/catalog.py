"""Read side of the hotel catalog, and its cache.

Caching is a decorator (`CachedHotelCatalog`) around the plain database reader
(`HotelCatalogQueries`). Neither knows about the other's job, and the write
services only tell a `CatalogInvalidator` that something changed.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict
from typing import Any, Protocol

from app.application.dto import HotelFilters, Page, Pagination
from app.application.ports import Cache, CatalogUnitOfWork
from app.domain.entities import Hotel, Room
from app.domain.exceptions import NotFoundError

HOTEL_LIST_TTL = 5 * 60
HOTEL_TTL = 10 * 60
HOTEL_ROOMS_TTL = 10 * 60


class HotelCatalog(Protocol):
    async def search(self, filters: HotelFilters, page: Pagination) -> Page[Hotel]: ...
    async def get(self, hotel_id: int) -> Hotel: ...
    async def list_rooms(self, hotel_id: int, page: Pagination) -> Page[Room]: ...
    async def list_owned(self, owner_id: int, page: Pagination) -> Page[Hotel]: ...


class CatalogCacheKeys:
    HOTEL_LISTS = "hotels:list:"

    @staticmethod
    def hotel(hotel_id: int) -> str:
        return f"hotel:{hotel_id}"

    @staticmethod
    def rooms_prefix(hotel_id: int) -> str:
        return f"hotel_rooms:{hotel_id}:"

    @classmethod
    def rooms(cls, hotel_id: int, page: Pagination) -> str:
        return f"{cls.rooms_prefix(hotel_id)}{page.limit}:{page.offset}"

    @classmethod
    def hotel_list(cls, filters: HotelFilters, page: Pagination) -> str:
        params = {**filters.active(), "limit": page.limit, "offset": page.offset}
        return cls.HOTEL_LISTS + json.dumps(params, sort_keys=True)


class HotelCatalogQueries:
    """Reads the catalog from the database. No caching."""

    def __init__(self, uow: CatalogUnitOfWork) -> None:
        self._uow = uow

    async def search(self, filters: HotelFilters, page: Pagination) -> Page[Hotel]:
        async with self._uow as uow:
            return await uow.hotels.search(filters.active(), page)

    async def get(self, hotel_id: int) -> Hotel:
        async with self._uow as uow:
            hotel = await uow.hotels.get(hotel_id)
        if hotel is None:
            raise NotFoundError("Hotel not found")
        return hotel

    async def list_rooms(self, hotel_id: int, page: Pagination) -> Page[Room]:
        async with self._uow as uow:
            if await uow.hotels.get(hotel_id) is None:
                raise NotFoundError("Hotel not found")
            return await uow.rooms.list_by_hotel(hotel_id, page)

    async def list_owned(self, owner_id: int, page: Pagination) -> Page[Hotel]:
        async with self._uow as uow:
            return await uow.hotels.list_by_owner(owner_id, page)


def _page_to_cache(page: Page[Hotel] | Page[Room]) -> dict[str, Any]:
    return {
        "items": [asdict(item) for item in page.items],
        "total": page.total,
        "limit": page.limit,
        "offset": page.offset,
    }


def _page_from_cache[T](data: dict[str, Any], build: Callable[..., T]) -> Page[T]:
    return Page(
        items=[build(**item) for item in data["items"]],
        total=data["total"],
        limit=data["limit"],
        offset=data["offset"],
    )


class CachedHotelCatalog:
    """Cache-aside decorator for any HotelCatalog."""

    def __init__(self, inner: HotelCatalog, cache: Cache) -> None:
        self._inner = inner
        self._cache = cache

    async def search(self, filters: HotelFilters, page: Pagination) -> Page[Hotel]:
        key = CatalogCacheKeys.hotel_list(filters, page)
        if (cached := await self._cache.get(key)) is not None:
            return _page_from_cache(cached, Hotel)
        result = await self._inner.search(filters, page)
        await self._cache.set(key, _page_to_cache(result), HOTEL_LIST_TTL)
        return result

    async def get(self, hotel_id: int) -> Hotel:
        key = CatalogCacheKeys.hotel(hotel_id)
        if (cached := await self._cache.get(key)) is not None:
            return Hotel(**cached)
        hotel = await self._inner.get(hotel_id)
        await self._cache.set(key, asdict(hotel), HOTEL_TTL)
        return hotel

    async def list_rooms(self, hotel_id: int, page: Pagination) -> Page[Room]:
        key = CatalogCacheKeys.rooms(hotel_id, page)
        if (cached := await self._cache.get(key)) is not None:
            return _page_from_cache(cached, Room)
        result = await self._inner.list_rooms(hotel_id, page)
        await self._cache.set(key, _page_to_cache(result), HOTEL_ROOMS_TTL)
        return result

    async def list_owned(self, owner_id: int, page: Pagination) -> Page[Hotel]:
        # Personal and rarely read: not worth caching.
        return await self._inner.list_owned(owner_id, page)


class CatalogCacheInvalidator:
    """Drops cached catalog data after a change."""

    def __init__(self, cache: Cache) -> None:
        self._cache = cache

    async def hotel_added(self) -> None:
        await self._cache.delete_prefix(CatalogCacheKeys.HOTEL_LISTS)

    async def hotel_changed(self, hotel_id: int) -> None:
        await self._cache.delete(CatalogCacheKeys.hotel(hotel_id))
        await self._cache.delete_prefix(CatalogCacheKeys.rooms_prefix(hotel_id))
        await self._cache.delete_prefix(CatalogCacheKeys.HOTEL_LISTS)

    async def rooms_changed(self, hotel_id: int) -> None:
        await self._cache.delete_prefix(CatalogCacheKeys.rooms_prefix(hotel_id))
