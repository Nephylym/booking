import pytest

from app.application.dto import RegisterUser
from app.application.services.login import (
    LOGIN_MAX_FAILURES_PER_EMAIL,
    LOGIN_MAX_FAILURES_PER_IP,
    LOGIN_WINDOW_SECONDS,
    LoginService,
)
from app.application.services.sessions import SessionService
from app.application.services.users import UserService
from app.domain.entities import User
from app.domain.exceptions import (
    AlreadyExistsError,
    AuthenticationError,
    TooManyRequestsError,
)
from tests.fakes import FakeDatabase, FakeRateLimiter, FakeSessionStore, FakeTokenService


async def test_register_hashes_password_and_normalizes_email(
    user_service: UserService, db: FakeDatabase
) -> None:
    user = await user_service.register(RegisterUser("A", "B", "", "New@Example.com", "secret123"))

    stored = db.users.rows[user.id]
    assert stored.email == "new@example.com"
    assert stored.hashed_password == "hashed:secret123"
    assert stored.points == 10_000


async def test_register_rejects_duplicate_email(user_service: UserService, user: User) -> None:
    with pytest.raises(AlreadyExistsError):
        await user_service.register(RegisterUser("A", "B", "", "OWNER@example.com", "secret123"))


async def test_login_starts_a_session(
    login_service: LoginService,
    user: User,
    session_store: FakeSessionStore,
    tokens: FakeTokenService,
) -> None:
    pair = await login_service.login("owner@example.com", "password1")

    refresh = tokens.issued[pair.refresh_token]
    assert pair.token_type == "bearer"
    assert await session_store.current_token(user.id, refresh["sid"]) == refresh["jti"]
    assert tokens.issued[pair.access_token]["sid"] == refresh["sid"]


@pytest.mark.parametrize(
    ("email", "password"),
    [("owner@example.com", "wrong"), ("missing@example.com", "password1")],
)
async def test_login_rejects_bad_credentials(
    login_service: LoginService, user: User, email: str, password: str
) -> None:
    with pytest.raises(AuthenticationError):
        await login_service.login(email, password)


async def test_refresh_rotates_tokens_within_the_session(
    login_service: LoginService,
    session_service: SessionService,
    user: User,
    tokens: FakeTokenService,
) -> None:
    first = await login_service.login("owner@example.com", "password1")

    second = await session_service.refresh(first.refresh_token)

    assert second.refresh_token != first.refresh_token
    assert tokens.issued[second.refresh_token]["sid"] == tokens.issued[first.refresh_token]["sid"]
    assert (await session_service.authenticate(second.access_token)).id == user.id


async def test_reused_refresh_token_revokes_the_session(
    login_service: LoginService, session_service: SessionService, user: User
) -> None:
    stolen = await login_service.login("owner@example.com", "password1")
    legit = await session_service.refresh(stolen.refresh_token)

    # Someone presents the already-used token: treat it as theft.
    with pytest.raises(AuthenticationError, match="reuse"):
        await session_service.refresh(stolen.refresh_token)

    # The whole session is gone, for the attacker and the owner alike.
    with pytest.raises(AuthenticationError):
        await session_service.refresh(legit.refresh_token)
    with pytest.raises(AuthenticationError):
        await session_service.authenticate(legit.access_token)


async def test_reuse_does_not_affect_other_sessions(
    login_service: LoginService, session_service: SessionService, user: User
) -> None:
    phone = await login_service.login("owner@example.com", "password1")
    laptop = await login_service.login("owner@example.com", "password1")
    await session_service.refresh(phone.refresh_token)

    with pytest.raises(AuthenticationError):
        await session_service.refresh(phone.refresh_token)

    assert await session_service.refresh(laptop.refresh_token)


async def test_refresh_rejects_access_token(
    login_service: LoginService, session_service: SessionService, user: User
) -> None:
    pair = await login_service.login("owner@example.com", "password1")
    with pytest.raises(AuthenticationError):
        await session_service.refresh(pair.access_token)


async def test_logout_ends_only_the_current_session(
    login_service: LoginService, session_service: SessionService, user: User
) -> None:
    phone = await login_service.login("owner@example.com", "password1")
    laptop = await login_service.login("owner@example.com", "password1")

    await session_service.end(await session_service.authenticate(phone.access_token))

    with pytest.raises(AuthenticationError):
        await session_service.refresh(phone.refresh_token)
    with pytest.raises(AuthenticationError):
        await session_service.authenticate(phone.access_token)
    assert await session_service.authenticate(laptop.access_token)


async def test_logout_everywhere(
    login_service: LoginService, session_service: SessionService, user: User
) -> None:
    sessions = [await login_service.login("owner@example.com", "password1") for _ in range(3)]

    await session_service.end_all(user.id)

    for pair in sessions:
        with pytest.raises(AuthenticationError):
            await session_service.authenticate(pair.access_token)


async def test_session_expires_with_its_refresh_window(
    login_service: LoginService,
    session_service: SessionService,
    user: User,
    session_store: FakeSessionStore,
    tokens: FakeTokenService,
) -> None:
    pair = await login_service.login("owner@example.com", "password1")
    key = (user.id, tokens.issued[pair.refresh_token]["sid"])

    assert session_store.ttls[key] == tokens.refresh_ttl_seconds
    del session_store.sessions[key]  # what Redis does when the TTL runs out

    with pytest.raises(AuthenticationError, match="expired"):
        await session_service.refresh(pair.refresh_token)


async def test_authenticate_reads_access_token(
    login_service: LoginService, session_service: SessionService, user: User
) -> None:
    pair = await login_service.login("owner@example.com", "password1")

    current = await session_service.authenticate(pair.access_token)

    assert current.id == user.id
    assert current.is_superuser is False
    assert current.session_id


async def test_authenticate_rejects_refresh_token(
    login_service: LoginService, session_service: SessionService, user: User
) -> None:
    pair = await login_service.login("owner@example.com", "password1")
    with pytest.raises(AuthenticationError):
        await session_service.authenticate(pair.refresh_token)


# ---------- login rate limiting ----------


async def test_login_blocked_after_too_many_failures(
    login_service: LoginService, user: User, rate_limiter: FakeRateLimiter
) -> None:
    for _ in range(LOGIN_MAX_FAILURES_PER_EMAIL):
        with pytest.raises(AuthenticationError):
            await login_service.login("owner@example.com", "wrong")

    # Even the correct password is refused while the window lasts.
    with pytest.raises(TooManyRequestsError) as error:
        await login_service.login("owner@example.com", "password1")
    assert error.value.retry_after_seconds == LOGIN_WINDOW_SECONDS

    rate_limiter.expire_all()
    assert await login_service.login("owner@example.com", "password1")


async def test_limit_is_case_insensitive(login_service: LoginService, user: User) -> None:
    for _ in range(LOGIN_MAX_FAILURES_PER_EMAIL):
        with pytest.raises(AuthenticationError):
            await login_service.login("OWNER@example.com", "wrong")
    with pytest.raises(TooManyRequestsError):
        await login_service.login("owner@example.com", "password1")


async def test_successful_login_resets_email_counter(
    login_service: LoginService, user: User, rate_limiter: FakeRateLimiter
) -> None:
    for _ in range(LOGIN_MAX_FAILURES_PER_EMAIL - 1):
        with pytest.raises(AuthenticationError):
            await login_service.login("owner@example.com", "wrong")

    await login_service.login("owner@example.com", "password1")

    assert await rate_limiter.attempts("login:email:owner@example.com") == 0


async def test_ip_limit_covers_many_emails(login_service: LoginService, user: User) -> None:
    for i in range(LOGIN_MAX_FAILURES_PER_IP):
        with pytest.raises(AuthenticationError):
            await login_service.login(f"user{i}@example.com", "x", client_ip="10.0.0.1")

    with pytest.raises(TooManyRequestsError):
        await login_service.login("owner@example.com", "password1", client_ip="10.0.0.1")
    # Another IP is not affected.
    assert await login_service.login("owner@example.com", "password1", client_ip="10.0.0.2")


async def test_unknown_email_failures_are_counted(
    login_service: LoginService, rate_limiter: FakeRateLimiter
) -> None:
    with pytest.raises(AuthenticationError):
        await login_service.login("ghost@example.com", "x")
    assert await rate_limiter.attempts("login:email:ghost@example.com") == 1
    assert rate_limiter.windows["login:email:ghost@example.com"] == LOGIN_WINDOW_SECONDS
