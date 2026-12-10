from datetime import date

import pytest

from app.application.dto import (
    AvailabilityQuery,
    BookingRequest,
    CreateHotel,
    CreateRoom,
    Pagination,
    UpdateRoom,
)
from app.application.services.bookings import BookingService
from app.application.services.catalog import CatalogCacheKeys, HotelCatalog
from app.application.services.hotels import HotelService
from app.application.services.rooms import RoomService
from app.domain.entities import Hotel, Room, User
from app.domain.exceptions import NotFoundError, PermissionDeniedError, ValidationError
from tests.fakes import FakeCache, FakeDatabase


async def test_get_room(room_service: RoomService, room: Room) -> None:
    assert await room_service.get(room.id) == room


async def test_get_missing_room(room_service: RoomService) -> None:
    with pytest.raises(NotFoundError):
        await room_service.get(404)


async def test_create_room_requires_existing_hotel(room_service: RoomService, user: User) -> None:
    with pytest.raises(NotFoundError):
        await room_service.create(user.id, CreateRoom(404, "1", 1, "single", 10))


async def test_create_room_requires_hotel_owner(
    room_service: RoomService, hotel: Hotel, other_user: User
) -> None:
    with pytest.raises(PermissionDeniedError):
        await room_service.create(
            other_user.id,
            CreateRoom(hotel.id, "1", 1, "single", 10),
        )


async def test_create_room_invalidates_hotel_rooms_cache(
    room_service: RoomService,
    hotel_catalog: HotelCatalog,
    hotel: Hotel,
    room: Room,
    user: User,
) -> None:
    assert (await hotel_catalog.list_rooms(hotel.id, Pagination())).total == 1
    await room_service.create(user.id, CreateRoom(hotel.id, "102", 1, "single", 50))
    assert (await hotel_catalog.list_rooms(hotel.id, Pagination())).total == 2


async def test_update_room(room_service: RoomService, room: Room, user: User) -> None:
    updated = await room_service.update(user.id, room.id, UpdateRoom(price=250))
    assert updated.price == 250
    assert updated.room_number == room.room_number


async def test_update_room_validates(room_service: RoomService, room: Room, user: User) -> None:
    with pytest.raises(ValidationError):
        await room_service.update(user.id, room.id, UpdateRoom(adults=0))


async def test_update_room_requires_owner(
    room_service: RoomService, room: Room, other_user: User
) -> None:
    with pytest.raises(PermissionDeniedError):
        await room_service.update(other_user.id, room.id, UpdateRoom(price=1))


async def test_delete_room(
    room_service: RoomService,
    room: Room,
    user: User,
    db: FakeDatabase,
    cache: FakeCache,
) -> None:
    await room_service.delete(user.id, room.id)

    assert db.rooms.rows[room.id].is_active is False
    assert not any(k.startswith(CatalogCacheKeys.rooms_prefix(room.hotel_id)) for k in cache.data)
    with pytest.raises(NotFoundError):
        await room_service.get(room.id)


async def test_delete_room_requires_owner(
    room_service: RoomService, room: Room, other_user: User
) -> None:
    with pytest.raises(PermissionDeniedError):
        await room_service.delete(other_user.id, room.id)


# ---------- availability search ----------


def stay(**kwargs: object) -> AvailabilityQuery:
    params: dict[str, object] = {"date_from": date(2030, 1, 10), "date_to": date(2030, 1, 13)}
    return AvailabilityQuery(**{**params, **kwargs})


async def test_available_rooms_include_price_for_stay(
    room_service: RoomService, room: Room
) -> None:
    page = await room_service.search_available(stay(), Pagination())

    assert [r.id for r in page.items] == [room.id]
    assert page.items[0].total_days == 3
    assert page.items[0].total_price == 300


async def test_booked_room_is_not_available(
    room_service: RoomService, booking_service: BookingService, room: Room, user: User
) -> None:
    await booking_service.create(
        user.id, BookingRequest(room.id, date(2030, 1, 12), date(2030, 1, 14))
    )

    overlapping = await room_service.search_available(stay(), Pagination())
    after = await room_service.search_available(
        stay(date_from=date(2030, 1, 14), date_to=date(2030, 1, 16)), Pagination()
    )

    assert overlapping.total == 0
    assert [r.id for r in after.items] == [room.id]


async def test_cancelled_booking_frees_the_room(
    room_service: RoomService, booking_service: BookingService, room: Room, user: User
) -> None:
    booking = await booking_service.create(
        user.id, BookingRequest(room.id, date(2030, 1, 10), date(2030, 1, 13))
    )
    await booking_service.cancel(user.id, booking.id)

    assert (await room_service.search_available(stay(), Pagination())).total == 1


async def test_available_rooms_filters(
    room_service: RoomService, hotel_service: HotelService, hotel: Hotel, room: Room, user: User
) -> None:
    lviv = await hotel_service.create(
        user.id, CreateHotel("Lviv Inn", "Ukraine", "Lviv", "Rynok 1", 3, False, False)
    )
    family = await room_service.create(
        user.id, CreateRoom(lviv.id, "1", adults=2, children=2, bed="double", price=80)
    )

    by_city = await room_service.search_available(stay(city="Lviv"), Pagination())
    with_kids = await room_service.search_available(stay(children=1), Pagination())
    cheap = await room_service.search_available(stay(max_price=90), Pagination())
    pricey = await room_service.search_available(stay(min_price=90), Pagination())
    big_group = await room_service.search_available(stay(adults=3), Pagination())
    one_hotel = await room_service.search_available(stay(hotel_id=hotel.id), Pagination())
    everything = await room_service.search_available(stay(), Pagination())

    assert [r.id for r in by_city.items] == [family.id]
    assert [r.id for r in with_kids.items] == [family.id]
    assert [r.id for r in cheap.items] == [family.id]
    assert [r.id for r in pricey.items] == [room.id]
    assert big_group.total == 0
    assert [r.id for r in one_hotel.items] == [room.id]
    assert [r.id for r in everything.items] == [family.id, room.id]  # cheapest first


async def test_rooms_of_deleted_hotel_are_not_available(
    room_service: RoomService, hotel_service: HotelService, hotel: Hotel, room: Room, user: User
) -> None:
    await hotel_service.delete(user.id, hotel.id)
    assert (await room_service.search_available(stay(), Pagination())).total == 0


async def test_availability_rejects_past_dates(room_service: RoomService) -> None:
    with pytest.raises(ValidationError):
        await room_service.search_available(
            stay(date_from=date(2029, 12, 30), date_to=date(2030, 1, 2)), Pagination()
        )


@pytest.mark.parametrize(
    "kwargs", [{"adults": 0}, {"children": -1}, {"min_price": 10, "max_price": 5}]
)
def test_availability_query_validation(kwargs: dict[str, int]) -> None:
    with pytest.raises(ValidationError):
        stay(**kwargs)
