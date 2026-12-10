from __future__ import annotations

import logging
import uuid

from app.application.dto import CurrentUser, TokenPair
from app.application.ports import SessionStore, TokenService, UsersUnitOfWork
from app.domain.entities import User
from app.domain.exceptions import AuthenticationError

logger = logging.getLogger(__name__)


class SessionService:
    """Login sessions and their tokens.

    Every login starts a session (one per device). A session keeps only its newest
    refresh token valid. If an older one is presented, it has been used before,
    which means it may have been stolen: the whole session is revoked, so neither
    the thief nor the owner can go on with it.
    """

    def __init__(self, uow: UsersUnitOfWork, tokens: TokenService, sessions: SessionStore) -> None:
        self._uow = uow
        self._tokens = tokens
        self._sessions = sessions

    async def start(self, user: User) -> TokenPair:
        return await self._issue(user, session_id=uuid.uuid4().hex)

    async def refresh(self, refresh_token: str) -> TokenPair:
        payload = self._tokens.decode(refresh_token, expected_type="refresh")
        user_id = int(payload["sub"])
        session_id = payload.get("sid")
        token_id = payload.get("jti")
        if not session_id or not token_id:
            raise AuthenticationError("Invalid refresh token")

        current_token_id = await self._sessions.current_token(user_id, session_id)
        if current_token_id is None:
            raise AuthenticationError("Session has expired or was revoked")
        if current_token_id != token_id:
            await self._sessions.revoke(user_id, session_id)
            logger.warning(
                "Refresh token reuse detected: user_id=%s session=%s; session revoked",
                user_id,
                session_id,
            )
            raise AuthenticationError("Refresh token reuse detected, please log in again")

        async with self._uow as uow:
            user = await uow.users.get(user_id)
        if user is None:
            await self._sessions.revoke(user_id, session_id)
            raise AuthenticationError("Invalid refresh token")

        return await self._issue(user, session_id=session_id)

    async def authenticate(self, access_token: str) -> CurrentUser:
        """Validate an access token. Tokens of revoked sessions stop working at once."""
        payload = self._tokens.decode(access_token, expected_type="access")
        user_id = int(payload["sub"])
        session_id = payload.get("sid")
        if not session_id or await self._sessions.current_token(user_id, session_id) is None:
            raise AuthenticationError("Session has expired or was revoked")
        return CurrentUser(
            id=user_id, is_superuser=bool(payload.get("superuser")), session_id=session_id
        )

    async def end(self, user: CurrentUser) -> None:
        """End the session the access token belongs to."""
        if user.session_id:
            await self._sessions.revoke(user.id, user.session_id)

    async def end_all(self, user_id: int) -> None:
        await self._sessions.revoke_all(user_id)

    async def _issue(self, user: User, session_id: str) -> TokenPair:
        user_id = user.require_id()
        token_id = uuid.uuid4().hex
        access = self._tokens.create_access_token(user_id, user.is_superuser, session_id)
        refresh = self._tokens.create_refresh_token(user_id, session_id, token_id)
        await self._sessions.save(user_id, session_id, token_id, self._tokens.refresh_ttl_seconds)
        return TokenPair(access_token=access, refresh_token=refresh)
