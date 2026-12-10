import pytest

from app.application.dto import CreateHotel, HotelFilters, Pagination, UpdateHotel
from app.application.services.catalog import CatalogCacheKeys, HotelCatalog
from app.application.services.hotels import HotelService
from app.domain.entities import Hotel, Room, User
from app.domain.exceptions import (
    AlreadyExistsError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from tests.fakes import FakeCache, FakeDatabase

PAGE = Pagination()


def hotel_data(name: str = "Other", city: str = "Lviv", gym: bool = True) -> CreateHotel:
    return CreateHotel(name, "Ukraine", city, "Street 1", 4, False, gym)


async def test_create_hotel_sets_owner(hotel_service: HotelService, user: User) -> None:
    hotel = await hotel_service.create(user.id, hotel_data())
    assert hotel.id is not None
    assert hotel.owner_id == user.id


async def test_create_hotel_rejects_duplicate_name(
    hotel_service: HotelService, user: User, hotel: Hotel
) -> None:
    with pytest.raises(AlreadyExistsError):
        await hotel_service.create(user.id, hotel_data(name="Grand"))


async def test_list_filters_hotels(
    hotel_catalog: HotelCatalog, hotel_service: HotelService, user: User, hotel: Hotel
) -> None:
    await hotel_service.create(user.id, hotel_data())

    lviv = await hotel_catalog.search(HotelFilters(city="Lviv"), PAGE)
    everything = await hotel_catalog.search(HotelFilters(), PAGE)

    assert [h.name for h in lviv.items] == ["Other"]
    assert {h.name for h in everything.items} == {"Grand", "Other"}


async def test_list_uses_cache(
    hotel_catalog: HotelCatalog, hotel: Hotel, cache: FakeCache, db: FakeDatabase
) -> None:
    await hotel_catalog.search(HotelFilters(city="Kyiv"), PAGE)
    db.hotels.rows.clear()  # if the DB were read again, the result would be empty

    cached = await hotel_catalog.search(HotelFilters(city="Kyiv"), PAGE)

    assert [h.name for h in cached.items] == ["Grand"]
    assert cache.ttls[CatalogCacheKeys.hotel_list(HotelFilters(city="Kyiv"), PAGE)] == 300


async def test_create_invalidates_list_cache(
    hotel_catalog: HotelCatalog, hotel_service: HotelService, user: User, hotel: Hotel
) -> None:
    assert (await hotel_catalog.search(HotelFilters(), PAGE)).total == 1
    await hotel_service.create(user.id, hotel_data())
    assert (await hotel_catalog.search(HotelFilters(), PAGE)).total == 2


async def test_get_hotel_and_cache(
    hotel_catalog: HotelCatalog, hotel: Hotel, cache: FakeCache
) -> None:
    found = await hotel_catalog.get(hotel.id)
    assert found == hotel
    assert CatalogCacheKeys.hotel(hotel.id) in cache.data


async def test_get_missing_hotel(hotel_catalog: HotelCatalog) -> None:
    with pytest.raises(NotFoundError):
        await hotel_catalog.get(404)


async def test_list_owned(
    hotel_catalog: HotelCatalog, hotel: Hotel, user: User, other_user: User
) -> None:
    assert [h.id for h in (await hotel_catalog.list_owned(user.id, PAGE)).items] == [hotel.id]
    assert (await hotel_catalog.list_owned(other_user.id, PAGE)).total == 0


async def test_list_rooms(hotel_catalog: HotelCatalog, hotel: Hotel, room: Room) -> None:
    rooms = await hotel_catalog.list_rooms(hotel.id, PAGE)
    assert [r.id for r in rooms.items] == [room.id]
    assert rooms.total == 1


async def test_list_rooms_of_missing_hotel(hotel_catalog: HotelCatalog) -> None:
    with pytest.raises(NotFoundError):
        await hotel_catalog.list_rooms(404, PAGE)


async def test_update_hotel(
    hotel_catalog: HotelCatalog,
    hotel_service: HotelService,
    hotel: Hotel,
    user: User,
    cache: FakeCache,
) -> None:
    await hotel_catalog.get(hotel.id)  # warm the cache

    updated = await hotel_service.update(user.id, hotel.id, UpdateHotel(gym=True))

    assert updated.gym is True
    assert updated.name == "Grand"
    assert (await hotel_catalog.get(hotel.id)).gym is True


async def test_update_validates_grade(
    hotel_service: HotelService, hotel: Hotel, user: User
) -> None:
    with pytest.raises(ValidationError):
        await hotel_service.update(user.id, hotel.id, UpdateHotel(grade=9))


async def test_update_rejects_taken_name(
    hotel_service: HotelService, hotel: Hotel, user: User
) -> None:
    await hotel_service.create(user.id, hotel_data())
    with pytest.raises(AlreadyExistsError):
        await hotel_service.update(user.id, hotel.id, UpdateHotel(name="Other"))


async def test_only_owner_can_update_or_delete(
    hotel_service: HotelService, hotel: Hotel, other_user: User
) -> None:
    with pytest.raises(PermissionDeniedError):
        await hotel_service.update(other_user.id, hotel.id, UpdateHotel(gym=True))
    with pytest.raises(PermissionDeniedError):
        await hotel_service.delete(other_user.id, hotel.id)


async def test_delete_soft_deletes_hotel_and_rooms(
    hotel_catalog: HotelCatalog,
    hotel_service: HotelService,
    hotel: Hotel,
    room: Room,
    user: User,
    db: FakeDatabase,
    cache: FakeCache,
) -> None:
    await hotel_catalog.list_rooms(hotel.id, PAGE)  # warm the cache

    await hotel_service.delete(user.id, hotel.id)

    assert db.hotels.rows[hotel.id].is_active is False
    assert db.rooms.rows[room.id].is_active is False
    assert not any(k.startswith(CatalogCacheKeys.rooms_prefix(hotel.id)) for k in cache.data)
    with pytest.raises(NotFoundError):
        await hotel_catalog.get(hotel.id)


async def test_search_paginates(
    hotel_catalog: HotelCatalog, hotel_service: HotelService, user: User
) -> None:
    for i in range(5):
        await hotel_service.create(user.id, hotel_data(name=f"H{i}"))

    first = await hotel_catalog.search(HotelFilters(), Pagination(limit=2, offset=0))
    last = await hotel_catalog.search(HotelFilters(), Pagination(limit=2, offset=4))

    assert [h.name for h in first.items] == ["H0", "H1"]
    assert first.total == 5
    assert [h.name for h in last.items] == ["H4"]


async def test_each_page_is_cached_separately(
    hotel_catalog: HotelCatalog, hotel: Hotel, cache: FakeCache
) -> None:
    await hotel_catalog.search(HotelFilters(), Pagination(limit=1, offset=0))
    await hotel_catalog.search(HotelFilters(), Pagination(limit=1, offset=1))
    assert CatalogCacheKeys.hotel_list(HotelFilters(), Pagination(limit=1, offset=0)) in cache.data
    assert CatalogCacheKeys.hotel_list(HotelFilters(), Pagination(limit=1, offset=1)) in cache.data


async def test_rooms_page_cache(
    hotel_catalog: HotelCatalog, hotel: Hotel, room: Room, cache: FakeCache
) -> None:
    await hotel_catalog.list_rooms(hotel.id, PAGE)
    assert CatalogCacheKeys.rooms(hotel.id, PAGE) in cache.data
    cached = await hotel_catalog.list_rooms(hotel.id, PAGE)
    assert [r.id for r in cached.items] == [room.id]


@pytest.mark.parametrize(("limit", "offset"), [(0, 0), (101, 0), (10, -1)])
def test_pagination_bounds(limit: int, offset: int) -> None:
    with pytest.raises(ValidationError):
        Pagination(limit=limit, offset=offset)
