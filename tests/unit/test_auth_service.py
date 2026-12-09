import pytest

from app.application.dto import RegisterUser
from app.application.services.auth import AuthService, refresh_token_key
from app.domain.entities import User
from app.domain.exceptions import AlreadyExistsError, AuthenticationError
from tests.fakes import FakeCache, FakeDatabase


async def test_register_hashes_password_and_normalizes_email(
    auth_service: AuthService, db: FakeDatabase
) -> None:
    user = await auth_service.register(RegisterUser("A", "B", "", "New@Example.com", "secret123"))

    stored = db.users.rows[user.id]
    assert stored.email == "new@example.com"
    assert stored.hashed_password == "hashed:secret123"
    assert stored.points == 10_000


async def test_register_rejects_duplicate_email(auth_service: AuthService, user: User) -> None:
    with pytest.raises(AlreadyExistsError):
        await auth_service.register(RegisterUser("A", "B", "", "OWNER@example.com", "secret123"))


async def test_login_returns_tokens_and_stores_refresh_token(
    auth_service: AuthService, user: User, cache: FakeCache
) -> None:
    tokens = await auth_service.login("owner@example.com", "password1")

    assert tokens.token_type == "bearer"
    assert await cache.get(refresh_token_key(user.id)) == tokens.refresh_token


@pytest.mark.parametrize(
    ("email", "password"),
    [("owner@example.com", "wrong"), ("missing@example.com", "password1")],
)
async def test_login_rejects_bad_credentials(
    auth_service: AuthService, user: User, email: str, password: str
) -> None:
    with pytest.raises(AuthenticationError):
        await auth_service.login(email, password)


async def test_refresh_rotates_tokens(auth_service: AuthService, user: User) -> None:
    first = await auth_service.login("owner@example.com", "password1")

    second = await auth_service.refresh(first.refresh_token)

    assert second.refresh_token != first.refresh_token
    # The old refresh token cannot be used again.
    with pytest.raises(AuthenticationError):
        await auth_service.refresh(first.refresh_token)


async def test_refresh_rejects_access_token(auth_service: AuthService, user: User) -> None:
    tokens = await auth_service.login("owner@example.com", "password1")
    with pytest.raises(AuthenticationError):
        await auth_service.refresh(tokens.access_token)


async def test_logout_revokes_refresh_token(auth_service: AuthService, user: User) -> None:
    tokens = await auth_service.login("owner@example.com", "password1")
    await auth_service.logout(user.id)
    with pytest.raises(AuthenticationError):
        await auth_service.refresh(tokens.refresh_token)


async def test_authenticate_reads_access_token(auth_service: AuthService, user: User) -> None:
    tokens = await auth_service.login("owner@example.com", "password1")

    current = auth_service.authenticate(tokens.access_token)

    assert current.id == user.id
    assert current.is_superuser is False


async def test_authenticate_rejects_refresh_token(auth_service: AuthService, user: User) -> None:
    tokens = await auth_service.login("owner@example.com", "password1")
    with pytest.raises(AuthenticationError):
        auth_service.authenticate(tokens.refresh_token)
