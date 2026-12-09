from __future__ import annotations

import logging
import uuid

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


logger = logging.getLogger(__name__)


def session_prefix(user_id: int) -> str:
    return f"refresh_session:{user_id}:"


def session_key(user_id: int, session_id: str) -> str:
    """Holds the id of the only refresh token of a session that is still valid."""
    return f"{session_prefix(user_id)}{session_id}"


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
        # Every login starts a new session (one per device).
        return await self._issue_tokens(user, session_id=uuid.uuid4().hex)

    async def refresh(self, refresh_token: str) -> TokenPair:
        """Rotate a refresh token.

        Each session keeps only its newest refresh token valid. If an older one is
        presented, it has been used before, which means it may have been stolen:
        the whole session is revoked, so neither the thief nor the owner can go on.
        """
        payload = self._tokens.decode(refresh_token, expected_type="refresh")
        user_id = int(payload["sub"])
        session_id = payload.get("sid")
        token_id = payload.get("jti")
        if not session_id or not token_id:
            raise AuthenticationError("Invalid refresh token")

        key = session_key(user_id, session_id)
        current_token_id = await self._cache.get(key)
        if current_token_id is None:
            raise AuthenticationError("Session has expired or was revoked")
        if current_token_id != token_id:
            await self._cache.delete(key)
            logger.warning(
                "Refresh token reuse detected: user_id=%s session=%s; session revoked",
                user_id,
                session_id,
            )
            raise AuthenticationError("Refresh token reuse detected, please log in again")

        async with self._uow as uow:
            user = await uow.users.get(user_id)
        if user is None:
            await self._cache.delete(key)
            raise AuthenticationError("Invalid refresh token")

        return await self._issue_tokens(user, session_id=session_id)

    async def logout(self, user: CurrentUser) -> None:
        """End the session the access token belongs to."""
        if user.session_id:
            await self._cache.delete(session_key(user.id, user.session_id))

    async def logout_everywhere(self, user_id: int) -> None:
        await self._cache.delete_prefix(session_prefix(user_id))

    async def is_session_active(self, user_id: int, session_id: str) -> bool:
        return await self._cache.get(session_key(user_id, session_id)) is not None

    async def authenticate(self, access_token: str) -> CurrentUser:
        """Validate an access token. Tokens of revoked sessions stop working at once."""
        payload = self._tokens.decode(access_token, expected_type="access")
        user_id = int(payload["sub"])
        session_id = payload.get("sid")
        if not session_id or not await self.is_session_active(user_id, session_id):
            raise AuthenticationError("Session has expired or was revoked")
        return CurrentUser(
            id=user_id, is_superuser=bool(payload.get("superuser")), session_id=session_id
        )

    async def _issue_tokens(self, user: User, session_id: str) -> TokenPair:
        assert user.id is not None
        token_id = uuid.uuid4().hex
        access = self._tokens.create_access_token(user.id, user.is_superuser, session_id)
        refresh = self._tokens.create_refresh_token(user.id, session_id, token_id)
        await self._cache.set(
            session_key(user.id, session_id), token_id, self._tokens.refresh_ttl_seconds
        )
        return TokenPair(access_token=access, refresh_token=refresh)

    async def _get_dummy_hash(self) -> str:
        if self._dummy_hash is None:
            self._dummy_hash = await self._hasher.hash(_DUMMY_PASSWORD)
        return self._dummy_hash
