import pytest

from app.application.dto import RegisterUser
from app.application.services.auth import (
    LOGIN_MAX_FAILURES_PER_EMAIL,
    LOGIN_MAX_FAILURES_PER_IP,
    LOGIN_WINDOW_SECONDS,
    AuthService,
    refresh_token_key,
)
from app.domain.entities import User
from app.domain.exceptions import (
    AlreadyExistsError,
    AuthenticationError,
    TooManyRequestsError,
)
from tests.fakes import FakeCache, FakeDatabase, FakeRateLimiter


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


# ---------- login rate limiting ----------


async def test_login_blocked_after_too_many_failures(
    auth_service: AuthService, user: User, rate_limiter: FakeRateLimiter
) -> None:
    for _ in range(LOGIN_MAX_FAILURES_PER_EMAIL):
        with pytest.raises(AuthenticationError):
            await auth_service.login("owner@example.com", "wrong")

    # Even the correct password is refused while the window lasts.
    with pytest.raises(TooManyRequestsError) as error:
        await auth_service.login("owner@example.com", "password1")
    assert error.value.retry_after_seconds == LOGIN_WINDOW_SECONDS

    rate_limiter.expire_all()
    assert await auth_service.login("owner@example.com", "password1")


async def test_limit_is_case_insensitive(auth_service: AuthService, user: User) -> None:
    for _ in range(LOGIN_MAX_FAILURES_PER_EMAIL):
        with pytest.raises(AuthenticationError):
            await auth_service.login("OWNER@example.com", "wrong")
    with pytest.raises(TooManyRequestsError):
        await auth_service.login("owner@example.com", "password1")


async def test_successful_login_resets_email_counter(
    auth_service: AuthService, user: User, rate_limiter: FakeRateLimiter
) -> None:
    for _ in range(LOGIN_MAX_FAILURES_PER_EMAIL - 1):
        with pytest.raises(AuthenticationError):
            await auth_service.login("owner@example.com", "wrong")

    await auth_service.login("owner@example.com", "password1")

    assert await rate_limiter.attempts("login:email:owner@example.com") == 0


async def test_ip_limit_covers_many_emails(auth_service: AuthService, user: User) -> None:
    for i in range(LOGIN_MAX_FAILURES_PER_IP):
        with pytest.raises(AuthenticationError):
            await auth_service.login(f"user{i}@example.com", "x", client_ip="10.0.0.1")

    with pytest.raises(TooManyRequestsError):
        await auth_service.login("owner@example.com", "password1", client_ip="10.0.0.1")
    # Another IP is not affected.
    assert await auth_service.login("owner@example.com", "password1", client_ip="10.0.0.2")


async def test_unknown_email_failures_are_counted(
    auth_service: AuthService, rate_limiter: FakeRateLimiter
) -> None:
    with pytest.raises(AuthenticationError):
        await auth_service.login("ghost@example.com", "x")
    assert await rate_limiter.attempts("login:email:ghost@example.com") == 1
    assert rate_limiter.windows["login:email:ghost@example.com"] == LOGIN_WINDOW_SECONDS
