from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.application.dto import CreateHotel, CreateRoom, RegisterUser
from app.application.services.bookings import BookingService
from app.application.services.catalog import (
    CachedHotelCatalog,
    CatalogCacheInvalidator,
    HotelCatalog,
    HotelCatalogQueries,
)
from app.application.services.hotels import HotelService
from app.application.services.login import LoginService, LoginThrottle
from app.application.services.rooms import RoomService
from app.application.services.sessions import SessionService
from app.application.services.users import UserService
from app.domain.entities import Hotel, Room, User
from app.main import create_app
from app.presentation.api.container import Container
from tests.fakes import (
    FakeCache,
    FakeDatabase,
    FakeNotifier,
    FakePasswordHasher,
    FakeRateLimiter,
    FakeSessionStore,
    FakeTokenService,
    FakeUnitOfWork,
    FixedClock,
)

TODAY = date(2030, 1, 1)


@pytest.fixture
def db() -> FakeDatabase:
    return FakeDatabase()


@pytest.fixture
def uow_factory(db: FakeDatabase) -> Callable[[], FakeUnitOfWork]:
    return lambda: FakeUnitOfWork(db)


@pytest.fixture
def cache() -> FakeCache:
    return FakeCache()


@pytest.fixture
def hasher() -> FakePasswordHasher:
    return FakePasswordHasher()


@pytest.fixture
def tokens() -> FakeTokenService:
    return FakeTokenService()


@pytest.fixture
def notifier() -> FakeNotifier:
    return FakeNotifier()


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(TODAY)


@pytest.fixture
def rate_limiter() -> FakeRateLimiter:
    return FakeRateLimiter()


@pytest.fixture
def session_store() -> FakeSessionStore:
    return FakeSessionStore()


@pytest.fixture
def container(
    uow_factory: Callable[[], FakeUnitOfWork],
    cache: FakeCache,
    hasher: FakePasswordHasher,
    tokens: FakeTokenService,
    clock: FixedClock,
    rate_limiter: FakeRateLimiter,
    session_store: FakeSessionStore,
) -> Container:
    return Container(
        uow_factory=uow_factory,
        cache=cache,
        hasher=hasher,
        tokens=tokens,
        clock=clock,
        rate_limiter=rate_limiter,
        session_store=session_store,
    )


# ---------- services ----------


@pytest.fixture
def user_service(container: Container) -> UserService:
    return UserService(container.uow_factory(), container.hasher, container.session_store)


@pytest.fixture
def session_service(container: Container) -> SessionService:
    return SessionService(container.uow_factory(), container.tokens, container.session_store)


@pytest.fixture
def login_service(container: Container, session_service: SessionService) -> LoginService:
    c = container
    return LoginService(c.uow_factory(), c.hasher, LoginThrottle(c.rate_limiter), session_service)


@pytest.fixture
def hotel_catalog(container: Container) -> HotelCatalog:
    return CachedHotelCatalog(HotelCatalogQueries(container.uow_factory()), container.cache)


@pytest.fixture
def hotel_service(container: Container) -> HotelService:
    return HotelService(container.uow_factory(), CatalogCacheInvalidator(container.cache))


@pytest.fixture
def room_service(container: Container) -> RoomService:
    c = container
    return RoomService(c.uow_factory(), CatalogCacheInvalidator(c.cache), c.clock)


@pytest.fixture
def booking_service(container: Container) -> BookingService:
    return BookingService(container.uow_factory(), container.clock)


# ---------- ready-made data ----------


@pytest.fixture
async def user(user_service: UserService) -> User:
    return await user_service.register(
        RegisterUser("Nikita", "Test", "", "owner@example.com", "password1")
    )


@pytest.fixture
async def other_user(user_service: UserService) -> User:
    return await user_service.register(
        RegisterUser("Other", "User", "", "other@example.com", "password1")
    )


@pytest.fixture
async def hotel(hotel_service: HotelService, user: User) -> Hotel:
    assert user.id is not None
    return await hotel_service.create(
        user.id,
        CreateHotel("Grand", "Ukraine", "Kyiv", "Khreshchatyk 1", 5, True, False),
    )


@pytest.fixture
async def room(room_service: RoomService, hotel: Hotel, user: User) -> Room:
    assert hotel.id is not None and user.id is not None
    return await room_service.create(
        user.id, CreateRoom(hotel.id, "101", adults=2, bed="double", price=100)
    )


# ---------- HTTP ----------


@pytest.fixture
def client(container: Container) -> Iterator[TestClient]:
    with TestClient(create_app(container)) as test_client:
        yield test_client


@pytest.fixture
def auth_headers(client: TestClient) -> Callable[[str], dict[str, str]]:
    """Register (if needed) and log in a user; return its Authorization header."""

    def make(email: str = "owner@example.com") -> dict[str, str]:
        client.post(
            "/auth/register",
            json={
                "name": "Nikita",
                "surname": "Test",
                "email": email,
                "password": "password1",
            },
        )
        response = client.post("/auth/login", data={"username": email, "password": "password1"})
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    return make
