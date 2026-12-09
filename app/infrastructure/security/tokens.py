from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from app.domain.exceptions import AuthenticationError


class JwtTokenService:
    ALGORITHM = "HS256"

    def __init__(self, secret_key: str, access_minutes: int, refresh_days: int) -> None:
        self._secret_key = secret_key
        self.access_ttl_seconds = access_minutes * 60
        self.refresh_ttl_seconds = refresh_days * 24 * 60 * 60

    def _encode(self, payload: dict[str, Any], ttl_seconds: int) -> str:
        now = datetime.now(UTC)
        payload = {
            "jti": uuid.uuid4().hex,
            **payload,
            "iat": now,
            "exp": now + timedelta(seconds=ttl_seconds),
        }
        return jwt.encode(payload, self._secret_key, algorithm=self.ALGORITHM)

    def create_access_token(self, user_id: int, is_superuser: bool, session_id: str) -> str:
        return self._encode(
            {"sub": str(user_id), "superuser": is_superuser, "sid": session_id, "type": "access"},
            self.access_ttl_seconds,
        )

    def create_refresh_token(self, user_id: int, session_id: str, token_id: str) -> str:
        return self._encode(
            {"sub": str(user_id), "sid": session_id, "jti": token_id, "type": "refresh"},
            self.refresh_ttl_seconds,
        )

    def decode(self, token: str, expected_type: str) -> dict[str, Any]:
        try:
            payload: dict[str, Any] = jwt.decode(
                token,
                self._secret_key,
                algorithms=[self.ALGORITHM],
                options={"require": ["exp", "sub"]},
            )
        except jwt.InvalidTokenError as exc:
            raise AuthenticationError("Could not validate credentials") from exc
        if payload.get("type") != expected_type:
            raise AuthenticationError("Could not validate credentials")
        return payload
