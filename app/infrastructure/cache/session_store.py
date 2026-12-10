from __future__ import annotations

import redis.asyncio as redis


class RedisSessionStore:
    """Login sessions in a Redis that never evicts keys (unlike the cache)."""

    def __init__(self, client: redis.Redis, prefix: str = "session:") -> None:
        self._client = client
        self._prefix = prefix

    def _user_prefix(self, user_id: int) -> str:
        return f"{self._prefix}{user_id}:"

    def _key(self, user_id: int, session_id: str) -> str:
        return f"{self._user_prefix(user_id)}{session_id}"

    async def current_token(self, user_id: int, session_id: str) -> str | None:
        value = await self._client.get(self._key(user_id, session_id))
        return None if value is None else str(value)

    async def save(self, user_id: int, session_id: str, token_id: str, ttl_seconds: int) -> None:
        await self._client.set(self._key(user_id, session_id), token_id, ex=ttl_seconds)

    async def revoke(self, user_id: int, session_id: str) -> None:
        await self._client.delete(self._key(user_id, session_id))

    async def revoke_all(self, user_id: int) -> None:
        keys = [k async for k in self._client.scan_iter(match=f"{self._user_prefix(user_id)}*")]
        if keys:
            await self._client.delete(*keys)
