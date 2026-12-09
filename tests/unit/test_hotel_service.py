import pytest

from app.application.dto import CreateHotel, HotelFilters, UpdateHotel
from app.application.services.hotels import (
    HotelService,
    hotel_key,
    hotel_list_key,
    hotel_rooms_key,
)
from app.domain.entities import Hotel, Room, User
from app.domain.exceptions import (
    AlreadyExistsError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from tests.fakes import FakeCache, FakeDatabase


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


async def test_list_filters_hotels(hotel_service: HotelService, user: User, hotel: Hotel) -> None:
    await hotel_service.create(user.id, hotel_data())

    lviv = await hotel_service.search(HotelFilters(city="Lviv"))
    everything = await hotel_service.search(HotelFilters())

    assert [h.name for h in lviv] == ["Other"]
    assert {h.name for h in everything} == {"Grand", "Other"}


async def test_list_uses_cache(
    hotel_service: HotelService, hotel: Hotel, cache: FakeCache, db: FakeDatabase
) -> None:
    await hotel_service.search(HotelFilters(city="Kyiv"))
    db.hotels.rows.clear()  # if the DB were read again, the result would be empty

    cached = await hotel_service.search(HotelFilters(city="Kyiv"))

    assert [h.name for h in cached] == ["Grand"]
    assert cache.ttls[hotel_list_key(HotelFilters(city="Kyiv"))] == 300


async def test_create_invalidates_list_cache(
    hotel_service: HotelService, user: User, hotel: Hotel
) -> None:
    assert len(await hotel_service.search(HotelFilters())) == 1
    await hotel_service.create(user.id, hotel_data())
    assert len(await hotel_service.search(HotelFilters())) == 2


async def test_get_hotel_and_cache(
    hotel_service: HotelService, hotel: Hotel, cache: FakeCache
) -> None:
    found = await hotel_service.get(hotel.id)
    assert found == hotel
    assert hotel_key(hotel.id) in cache.data


async def test_get_missing_hotel(hotel_service: HotelService) -> None:
    with pytest.raises(NotFoundError):
        await hotel_service.get(404)


async def test_list_owned(
    hotel_service: HotelService, hotel: Hotel, user: User, other_user: User
) -> None:
    assert [h.id for h in await hotel_service.list_owned(user.id)] == [hotel.id]
    assert await hotel_service.list_owned(other_user.id) == []


async def test_list_rooms(hotel_service: HotelService, hotel: Hotel, room: Room) -> None:
    rooms = await hotel_service.list_rooms(hotel.id)
    assert [r.id for r in rooms] == [room.id]


async def test_list_rooms_of_missing_hotel(hotel_service: HotelService) -> None:
    with pytest.raises(NotFoundError):
        await hotel_service.list_rooms(404)


async def test_update_hotel(
    hotel_service: HotelService, hotel: Hotel, user: User, cache: FakeCache
) -> None:
    await hotel_service.get(hotel.id)  # warm the cache

    updated = await hotel_service.update(user.id, hotel.id, UpdateHotel(gym=True))

    assert updated.gym is True
    assert updated.name == "Grand"
    assert (await hotel_service.get(hotel.id)).gym is True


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
    hotel_service: HotelService,
    hotel: Hotel,
    room: Room,
    user: User,
    db: FakeDatabase,
    cache: FakeCache,
) -> None:
    await hotel_service.list_rooms(hotel.id)  # warm the cache

    await hotel_service.delete(user.id, hotel.id)

    assert db.hotels.rows[hotel.id].is_active is False
    assert db.rooms.rows[room.id].is_active is False
    assert hotel_rooms_key(hotel.id) not in cache.data
    with pytest.raises(NotFoundError):
        await hotel_service.get(hotel.id)
