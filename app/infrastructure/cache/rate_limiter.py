from __future__ import annotations

import redis.asyncio as redis


class RedisRateLimiter:
    """Fixed-window counter: the window starts with the first attempt."""

    def __init__(self, client: redis.Redis, prefix: str = "ratelimit:") -> None:
        self._client = client
        self._prefix = prefix

    async def attempts(self, key: str) -> int:
        value = await self._client.get(self._prefix + key)
        return int(value) if value is not None else 0

    async def hit(self, key: str, window_seconds: int) -> int:
        full_key = self._prefix + key
        async with self._client.pipeline(transaction=True) as pipe:
            pipe.incr(full_key)
            pipe.expire(full_key, window_seconds, nx=True)
            count, _ = await pipe.execute()
        return int(count)

    async def reset(self, key: str) -> None:
        await self._client.delete(self._prefix + key)
