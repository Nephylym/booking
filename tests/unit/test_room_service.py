import pytest

from app.application.dto import CreateRoom, UpdateRoom
from app.application.services.hotels import HotelService, hotel_rooms_key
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
    hotel_service: HotelService,
    hotel: Hotel,
    room: Room,
    user: User,
) -> None:
    assert len(await hotel_service.list_rooms(hotel.id)) == 1
    await room_service.create(user.id, CreateRoom(hotel.id, "102", 1, "single", 50))
    assert len(await hotel_service.list_rooms(hotel.id)) == 2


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
    assert hotel_rooms_key(room.hotel_id) not in cache.data
    with pytest.raises(NotFoundError):
        await room_service.get(room.id)


async def test_delete_room_requires_owner(
    room_service: RoomService, room: Room, other_user: User
) -> None:
    with pytest.raises(PermissionDeniedError):
        await room_service.delete(other_user.id, room.id)
