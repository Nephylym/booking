"""Application services wired to real Postgres and Redis."""

import asyncio
from collections.abc import Callable
from datetime import date

import pytest

from app.application.dto import (
    BookingRequest,
    CreateHotel,
    CreateRoom,
    HotelFilters,
    Pagination,
    RegisterUser,
)
from app.application.services.auth import AuthService
from app.application.services.bookings import BookingService
from app.application.services.hotels import HotelService
from app.application.services.outbox import OutboxRelay, default_handlers
from app.application.services.rooms import RoomService
from app.domain.entities import User
from app.domain.exceptions import AuthenticationError, RoomUnavailableError
from app.infrastructure.cache.rate_limiter import RedisRateLimiter
from app.infrastructure.cache.redis_cache import RedisCache
from app.infrastructure.db.uow import SqlUnitOfWork
from app.infrastructure.security.passwords import Argon2PasswordHasher
from app.infrastructure.security.tokens import JwtTokenService
from tests.fakes import FakeNotifier, FixedClock

UowFactory = Callable[[], SqlUnitOfWork]


async def test_full_flow(
    sql_uow_factory: UowFactory, redis_cache: RedisCache, redis_limiter: RedisRateLimiter
) -> None:
    clock = FixedClock(date(2030, 1, 1))
    tokens = JwtTokenService("k" * 32, access_minutes=15, refresh_days=7)
    auth = AuthService(
        sql_uow_factory(), Argon2PasswordHasher(), tokens, redis_cache, redis_limiter
    )
    hotels = HotelService(sql_uow_factory(), redis_cache)
    rooms = RoomService(sql_uow_factory(), redis_cache, clock)
    bookings = BookingService(sql_uow_factory(), clock)

    owner = await auth.register(RegisterUser("O", "W", "", "owner@example.com", "password1"))
    guest = await auth.register(RegisterUser("G", "U", "", "guest@example.com", "password1"))
    pair = await auth.login("guest@example.com", "password1")
    assert (await auth.authenticate(pair.access_token)).id == guest.id
    rotated = await auth.refresh(pair.refresh_token)
    with pytest.raises(AuthenticationError, match="reuse"):
        await auth.refresh(pair.refresh_token)
    with pytest.raises(AuthenticationError):
        await auth.authenticate(rotated.access_token)

    hotel = await hotels.create(
        owner.id, CreateHotel("Grand", "Ukraine", "Kyiv", "Street 1", 5, True, False)
    )
    room = await rooms.create(owner.id, CreateRoom(hotel.id, "101", 2, "double", 100))
    assert (await hotels.search(HotelFilters(city="Kyiv"), Pagination())).total == 1
    assert (await hotels.list_rooms(hotel.id, Pagination())).total == 1  # now cached
    await rooms.create(owner.id, CreateRoom(hotel.id, "102", 1, "single", 50))
    assert (await hotels.list_rooms(hotel.id, Pagination())).total == 2  # cache cleared

    request = BookingRequest(room.id, date(2030, 1, 10), date(2030, 1, 13))
    booking = await bookings.create(guest.id, request)
    notifier = FakeNotifier()
    relay = OutboxRelay(sql_uow_factory(), default_handlers(notifier), clock)
    assert (await relay.relay_once()).sent == 1
    assert notifier.sent[0].booking_id == booking.id
    assert (await relay.relay_once()).sent == 0

    cancelled = await bookings.cancel(guest.id, booking.id)
    assert cancelled.total_price == 300
    async with sql_uow_factory() as uow:
        refreshed = await uow.users.get(guest.id)
    assert refreshed is not None and refreshed.points == 10_000


async def test_concurrent_bookings_of_same_room(sql_uow_factory: UowFactory) -> None:
    """Row locks make concurrent requests for the same dates book the room only once."""
    clock = FixedClock(date(2030, 1, 1))
    hotels = HotelService(sql_uow_factory(), _NoCache())
    rooms = RoomService(sql_uow_factory(), _NoCache(), clock)

    async with sql_uow_factory() as uow:
        users = [
            await uow.users.add(User("U", "S", "", f"u{i}@example.com", "h")) for i in range(5)
        ]
        await uow.commit()

    hotel = await hotels.create(
        users[0].id, CreateHotel("Grand", "Ukraine", "Kyiv", "Street 1", 5, True, False)
    )
    room = await rooms.create(users[0].id, CreateRoom(hotel.id, "101", 2, "double", 100))
    request = BookingRequest(room.id, date(2030, 1, 10), date(2030, 1, 13))

    async def attempt(user_id: int) -> str:
        service = BookingService(sql_uow_factory(), clock)
        try:
            await service.create(user_id, request)
            return "booked"
        except RoomUnavailableError:
            return "busy"

    results = await asyncio.gather(*(attempt(u.id) for u in users))

    assert sorted(results) == ["booked", "busy", "busy", "busy", "busy"]


class _NoCache:
    async def get(self, key: str) -> None:
        return None

    async def set(self, key: str, value: object, ttl_seconds: int) -> None:
        return None

    async def delete(self, key: str) -> None:
        return None

    async def delete_prefix(self, prefix: str) -> None:
        return None
