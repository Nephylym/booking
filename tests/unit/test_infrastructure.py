"""Infrastructure adapters tested without real services (Redis/SMTP are mocked)."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import jwt
import pytest
from redis import exceptions as redis_exceptions

from app.domain.exceptions import AuthenticationError
from app.infrastructure.cache.eviction_guard import warn_if_evicting
from app.infrastructure.cache.rate_limiter import RedisRateLimiter
from app.infrastructure.cache.redis_cache import RedisCache
from app.infrastructure.notifications.email import build_booking_email, send_email
from app.infrastructure.security.passwords import Argon2PasswordHasher
from app.infrastructure.security.tokens import JwtTokenService

SECRET = "s" * 32


class TestJwtTokenService:
    service = JwtTokenService(SECRET, access_minutes=15, refresh_days=7)

    def test_access_token_round_trip(self) -> None:
        token = self.service.create_access_token(5, is_superuser=True, session_id="s1")
        payload = self.service.decode(token, expected_type="access")
        assert payload["sub"] == "5"
        assert payload["superuser"] is True
        assert payload["sid"] == "s1"

    def test_refresh_token_carries_session_and_id(self) -> None:
        token = self.service.create_refresh_token(1, session_id="s1", token_id="t1")
        payload = self.service.decode(token, expected_type="refresh")
        assert (payload["sid"], payload["jti"]) == ("s1", "t1")

    def test_wrong_type_rejected(self) -> None:
        token = self.service.create_refresh_token(1, "s1", "t1")
        with pytest.raises(AuthenticationError):
            self.service.decode(token, expected_type="access")

    def test_expired_token_rejected(self) -> None:
        expired = jwt.encode(
            {"sub": "1", "type": "access", "exp": datetime.now(UTC) - timedelta(1)},
            SECRET,
            algorithm="HS256",
        )
        with pytest.raises(AuthenticationError):
            self.service.decode(expired, expected_type="access")

    def test_foreign_signature_rejected(self) -> None:
        other = JwtTokenService("x" * 32, 15, 7).create_access_token(1, False, "s1")
        with pytest.raises(AuthenticationError):
            self.service.decode(other, expected_type="access")


async def test_argon2_hasher() -> None:
    hasher = Argon2PasswordHasher()
    hashed = await hasher.hash("password1")
    assert hashed != "password1"
    assert await hasher.verify("password1", hashed)
    assert not await hasher.verify("wrong", hashed)


class TestRedisCache:
    @pytest.fixture
    def client(self) -> MagicMock:
        client = MagicMock()
        client.get = AsyncMock()
        client.set = AsyncMock()
        client.delete = AsyncMock()
        return client

    async def test_set_serializes_json(self, client: MagicMock) -> None:
        await RedisCache(client).set("k", {"a": 1}, ttl_seconds=60)
        client.set.assert_awaited_once_with("k", '{"a": 1}', ex=60)

    async def test_get_deserializes_json(self, client: MagicMock) -> None:
        client.get.return_value = "[1, 2]"
        assert await RedisCache(client).get("k") == [1, 2]

    async def test_get_missing(self, client: MagicMock) -> None:
        client.get.return_value = None
        assert await RedisCache(client).get("k") is None

    async def test_delete_prefix_uses_wildcard(self, client: MagicMock) -> None:
        async def scan_iter(match: str):  # type: ignore[no-untyped-def]
            assert match == "hotels:list:*"
            for key in ("hotels:list:a", "hotels:list:b"):
                yield key

        client.scan_iter = scan_iter
        await RedisCache(client).delete_prefix("hotels:list:")
        client.delete.assert_awaited_once_with("hotels:list:a", "hotels:list:b")


def test_booking_email_content() -> None:
    message = build_booking_email(
        sender="noreply@example.com",
        recipient="guest@example.com",
        booking_id=7,
        room_number="101",
        date_from="2030-01-10",
        date_to="2030-01-13",
        total_price=300,
    )
    assert message["Subject"] == "Booking #7 confirmed"
    assert message["To"] == "guest@example.com"
    body = message.get_content()
    assert "room 101" in body
    assert "300 points" in body


def test_send_email_uses_smtp() -> None:
    message = build_booking_email(
        sender="a@example.com",
        recipient="b@example.com",
        booking_id=1,
        room_number="1",
        date_from="2030-01-01",
        date_to="2030-01-02",
        total_price=1,
    )
    with patch("app.infrastructure.notifications.email.smtplib.SMTP") as smtp:
        send_email(message, host="smtp.test", port=587, user="a@example.com", password="p")

    server = smtp.return_value.__enter__.return_value
    smtp.assert_called_once_with("smtp.test", 587, timeout=30)
    server.starttls.assert_called_once()
    server.login.assert_called_once_with("a@example.com", "p")
    server.send_message.assert_called_once_with(message)


class TestRedisRateLimiter:
    async def test_attempts_and_reset(self) -> None:
        client = MagicMock()
        client.get = AsyncMock(side_effect=["3", None])
        client.delete = AsyncMock()
        limiter = RedisRateLimiter(client)

        assert await limiter.attempts("login:email:a") == 3
        assert await limiter.attempts("login:email:b") == 0
        await limiter.reset("login:email:a")

        client.get.assert_any_await("ratelimit:login:email:a")
        client.delete.assert_awaited_once_with("ratelimit:login:email:a")

    async def test_hit_increments_and_sets_window_once(self) -> None:
        pipe = MagicMock()
        pipe.execute = AsyncMock(return_value=[2, False])
        pipe.__aenter__ = AsyncMock(return_value=pipe)
        pipe.__aexit__ = AsyncMock(return_value=None)
        client = MagicMock()
        client.pipeline.return_value = pipe

        count = await RedisRateLimiter(client).hit("k", window_seconds=900)

        assert count == 2
        pipe.incr.assert_called_once_with("ratelimit:k")
        pipe.expire.assert_called_once_with("ratelimit:k", 900, nx=True)


class TestEvictionGuard:
    @pytest.mark.parametrize(
        ("policy", "warns"), [("noeviction", False), ("allkeys-lru", True), ("volatile-lru", True)]
    )
    async def test_warns_unless_noeviction(
        self, policy: str, warns: bool, caplog: pytest.LogCaptureFixture
    ) -> None:
        client = MagicMock()
        client.config_get = AsyncMock(return_value={"maxmemory-policy": policy})

        assert await warn_if_evicting(client, "state") == policy
        assert ("may delete sessions" in caplog.text) is warns

    async def test_config_disabled_is_not_an_error(self) -> None:
        client = MagicMock()
        client.config_get = AsyncMock(side_effect=redis_exceptions.ResponseError("unknown command"))
        assert await warn_if_evicting(client, "state") is None
