"""The catalog cache is a decorator: these tests check it in isolation."""

from dataclasses import dataclass, field

from app.application.dto import HotelFilters, Page, Pagination
from app.application.services.catalog import (
    CachedHotelCatalog,
    CatalogCacheInvalidator,
    CatalogCacheKeys,
)
from app.domain.entities import Hotel, Room
from tests.fakes import FakeCache

PAGE = Pagination()
HOTEL = Hotel("Grand", "UA", "Kyiv", "Street 1", 5, True, False, owner_id=1, id=1)
ROOM = Room(hotel_id=1, room_number="101", adults=2, bed="double", price=100, id=1)


@dataclass
class CountingCatalog:
    """A HotelCatalog stand-in that records how often each method is called."""

    calls: list[str] = field(default_factory=list)

    async def search(self, filters: HotelFilters, page: Pagination) -> Page[Hotel]:
        self.calls.append("search")
        return Page.of([HOTEL], 1, page)

    async def get(self, hotel_id: int) -> Hotel:
        self.calls.append("get")
        return HOTEL

    async def list_rooms(self, hotel_id: int, page: Pagination) -> Page[Room]:
        self.calls.append("list_rooms")
        return Page.of([ROOM], 1, page)

    async def list_owned(self, owner_id: int, page: Pagination) -> Page[Hotel]:
        self.calls.append("list_owned")
        return Page.of([HOTEL], 1, page)


async def test_reads_hit_the_inner_catalog_once() -> None:
    inner, cache = CountingCatalog(), FakeCache()
    catalog = CachedHotelCatalog(inner, cache)

    for _ in range(3):
        assert (await catalog.search(HotelFilters(city="Kyiv"), PAGE)).items == [HOTEL]
        assert await catalog.get(1) == HOTEL
        assert (await catalog.list_rooms(1, PAGE)).items == [ROOM]

    assert inner.calls == ["search", "get", "list_rooms"]


async def test_personal_lists_are_not_cached() -> None:
    inner = CountingCatalog()
    catalog = CachedHotelCatalog(inner, FakeCache())
    await catalog.list_owned(1, PAGE)
    await catalog.list_owned(1, PAGE)
    assert inner.calls == ["list_owned", "list_owned"]


async def test_invalidator_drops_only_affected_keys() -> None:
    cache = FakeCache()
    catalog = CachedHotelCatalog(CountingCatalog(), cache)
    await catalog.search(HotelFilters(), PAGE)
    await catalog.get(1)
    await catalog.list_rooms(1, PAGE)
    await cache.set(CatalogCacheKeys.hotel(2), {"other": True}, 60)
    invalidator = CatalogCacheInvalidator(cache)

    await invalidator.rooms_changed(1)
    assert CatalogCacheKeys.rooms(1, PAGE) not in cache.data
    assert CatalogCacheKeys.hotel(1) in cache.data

    await invalidator.hotel_changed(1)
    assert CatalogCacheKeys.hotel(1) not in cache.data
    assert CatalogCacheKeys.hotel_list(HotelFilters(), PAGE) not in cache.data
    assert CatalogCacheKeys.hotel(2) in cache.data  # other hotels keep their cache


async def test_new_hotel_clears_lists_only() -> None:
    cache = FakeCache()
    catalog = CachedHotelCatalog(CountingCatalog(), cache)
    await catalog.search(HotelFilters(), PAGE)
    await catalog.get(1)

    await CatalogCacheInvalidator(cache).hotel_added()

    assert CatalogCacheKeys.hotel_list(HotelFilters(), PAGE) not in cache.data
    assert CatalogCacheKeys.hotel(1) in cache.data
