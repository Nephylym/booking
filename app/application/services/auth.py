from __future__ import annotations

from app.application.dto import CurrentUser, RegisterUser, TokenPair
from app.application.ports import Cache, PasswordHasher, RateLimiter, TokenService, UnitOfWork
from app.domain.entities import User
from app.domain.exceptions import (
    AlreadyExistsError,
    AuthenticationError,
    TooManyRequestsError,
)

_DUMMY_PASSWORD = "dummy-password-for-timing"  # noqa: S105

# Failed logins allowed per window, per email and per client IP.
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_MAX_FAILURES_PER_EMAIL = 5
LOGIN_MAX_FAILURES_PER_IP = 20


def refresh_token_key(user_id: int) -> str:
    return f"refresh_token:{user_id}"


class AuthService:
    """Registration, login, token refresh and access-token verification."""

    def __init__(
        self,
        uow: UnitOfWork,
        hasher: PasswordHasher,
        tokens: TokenService,
        cache: Cache,
        rate_limiter: RateLimiter,
    ) -> None:
        self._uow = uow
        self._hasher = hasher
        self._tokens = tokens
        self._cache = cache
        self._limiter = rate_limiter
        self._dummy_hash: str | None = None

    async def register(self, data: RegisterUser) -> User:
        email = data.email.lower()
        async with self._uow as uow:
            if await uow.users.get_by_email(email):
                raise AlreadyExistsError("User with this email already exists")
            user = User(
                name=data.name,
                surname=data.surname,
                patronymic=data.patronymic,
                email=email,
                hashed_password=await self._hasher.hash(data.password),
            )
            user = await uow.users.add(user)
            await uow.commit()
        return user

    async def login(self, email: str, password: str, client_ip: str | None = None) -> TokenPair:
        email = email.lower()
        limits = {f"login:email:{email}": LOGIN_MAX_FAILURES_PER_EMAIL}
        if client_ip:
            limits[f"login:ip:{client_ip}"] = LOGIN_MAX_FAILURES_PER_IP

        for key, limit in limits.items():
            if await self._limiter.attempts(key) >= limit:
                raise TooManyRequestsError(
                    "Too many failed login attempts, try again later",
                    retry_after_seconds=LOGIN_WINDOW_SECONDS,
                )

        async with self._uow as uow:
            user = await uow.users.get_by_email(email)

        if user is None:
            # Spend the same time as a real check so attackers cannot probe emails.
            await self._hasher.verify(password, await self._get_dummy_hash())
            valid = False
        else:
            valid = await self._hasher.verify(password, user.hashed_password)

        if not valid or user is None:
            for key in limits:
                await self._limiter.hit(key, LOGIN_WINDOW_SECONDS)
            raise AuthenticationError("Incorrect email or password")

        await self._limiter.reset(f"login:email:{email}")
        return await self._issue_tokens(user)

    async def refresh(self, refresh_token: str) -> TokenPair:
        payload = self._tokens.decode(refresh_token, expected_type="refresh")
        user_id = int(payload["sub"])

        stored = await self._cache.get(refresh_token_key(user_id))
        if stored != refresh_token:
            raise AuthenticationError("Invalid refresh token")

        async with self._uow as uow:
            user = await uow.users.get(user_id)
        if user is None:
            raise AuthenticationError("Invalid refresh token")

        return await self._issue_tokens(user)

    async def logout(self, user_id: int) -> None:
        await self._cache.delete(refresh_token_key(user_id))

    def authenticate(self, access_token: str) -> CurrentUser:
        payload = self._tokens.decode(access_token, expected_type="access")
        return CurrentUser(id=int(payload["sub"]), is_superuser=bool(payload.get("superuser")))

    async def _issue_tokens(self, user: User) -> TokenPair:
        assert user.id is not None
        access = self._tokens.create_access_token(user.id, user.is_superuser)
        refresh = self._tokens.create_refresh_token(user.id)
        await self._cache.set(refresh_token_key(user.id), refresh, self._tokens.refresh_ttl_seconds)
        return TokenPair(access_token=access, refresh_token=refresh)

    async def _get_dummy_hash(self) -> str:
        if self._dummy_hash is None:
            self._dummy_hash = await self._hasher.hash(_DUMMY_PASSWORD)
        return self._dummy_hash
