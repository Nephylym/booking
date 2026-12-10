from __future__ import annotations

from app.application.dto import TokenPair
from app.application.ports import PasswordHasher, RateLimiter, UsersUnitOfWork
from app.application.services.sessions import SessionService
from app.domain.entities import User
from app.domain.exceptions import AuthenticationError, TooManyRequestsError

_DUMMY_PASSWORD = "dummy-password-for-timing"  # noqa: S105

# Failed logins allowed per window, per email and per client IP.
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_MAX_FAILURES_PER_EMAIL = 5
LOGIN_MAX_FAILURES_PER_IP = 20


def email_key(email: str) -> str:
    return f"login:email:{email}"


def ip_key(client_ip: str) -> str:
    return f"login:ip:{client_ip}"


class LoginThrottle:
    """Brute-force policy: how many failed logins are allowed, and for how long."""

    def __init__(self, limiter: RateLimiter) -> None:
        self._limiter = limiter

    @staticmethod
    def _limits(email: str, client_ip: str | None) -> dict[str, int]:
        limits = {email_key(email): LOGIN_MAX_FAILURES_PER_EMAIL}
        if client_ip:
            limits[ip_key(client_ip)] = LOGIN_MAX_FAILURES_PER_IP
        return limits

    async def ensure_allowed(self, email: str, client_ip: str | None) -> None:
        for key, limit in self._limits(email, client_ip).items():
            if await self._limiter.attempts(key) >= limit:
                raise TooManyRequestsError(
                    "Too many failed login attempts, try again later",
                    retry_after_seconds=LOGIN_WINDOW_SECONDS,
                )

    async def record_failure(self, email: str, client_ip: str | None) -> None:
        for key in self._limits(email, client_ip):
            await self._limiter.hit(key, LOGIN_WINDOW_SECONDS)

    async def record_success(self, email: str) -> None:
        await self._limiter.reset(email_key(email))


class LoginService:
    """Checks credentials and starts a session."""

    def __init__(
        self,
        uow: UsersUnitOfWork,
        hasher: PasswordHasher,
        throttle: LoginThrottle,
        sessions: SessionService,
    ) -> None:
        self._uow = uow
        self._hasher = hasher
        self._throttle = throttle
        self._sessions = sessions
        self._dummy_hash: str | None = None

    async def login(self, email: str, password: str, client_ip: str | None = None) -> TokenPair:
        email = email.lower()
        await self._throttle.ensure_allowed(email, client_ip)

        user = await self._check_credentials(email, password)
        if user is None:
            await self._throttle.record_failure(email, client_ip)
            raise AuthenticationError("Incorrect email or password")

        await self._throttle.record_success(email)
        return await self._sessions.start(user)

    async def _check_credentials(self, email: str, password: str) -> User | None:
        async with self._uow as uow:
            user = await uow.users.get_by_email(email)
        if user is None:
            # Spend the same time as a real check so attackers cannot probe emails.
            await self._hasher.verify(password, await self._get_dummy_hash())
            return None
        return user if await self._hasher.verify(password, user.hashed_password) else None

    async def _get_dummy_hash(self) -> str:
        if self._dummy_hash is None:
            self._dummy_hash = await self._hasher.hash(_DUMMY_PASSWORD)
        return self._dummy_hash
