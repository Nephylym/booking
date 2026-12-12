import redis.asyncio as redis

from app.infrastructure.cache.eviction_guard import warn_if_evicting
from app.infrastructure.cache.rate_limiter import RedisRateLimiter
from app.infrastructure.cache.redis_cache import RedisCache
from app.infrastructure.cache.session_store import RedisSessionStore


async def test_cache_round_trip_and_prefix_delete(redis_cache: RedisCache) -> None:
    await redis_cache.set("hotels:list:a", {"items": [1]}, ttl_seconds=60)
    await redis_cache.set("hotels:list:b", [2], ttl_seconds=60)
    await redis_cache.set("hotel:1", {"name": "Grand"}, ttl_seconds=60)

    assert await redis_cache.get("hotels:list:a") == {"items": [1]}

    await redis_cache.delete_prefix("hotels:list:")

    assert await redis_cache.get("hotels:list:a") is None
    assert await redis_cache.get("hotels:list:b") is None
    assert await redis_cache.get("hotel:1") == {"name": "Grand"}


async def test_cache_ttl(redis_cache: RedisCache, redis_client: redis.Redis) -> None:
    await redis_cache.set("k", 1, ttl_seconds=30)
    assert 0 < await redis_client.ttl("k") <= 30


async def test_rate_limiter_window(
    redis_limiter: RedisRateLimiter, redis_client: redis.Redis
) -> None:
    assert await redis_limiter.attempts("login:email:a") == 0
    assert await redis_limiter.hit("login:email:a", window_seconds=900) == 1
    assert await redis_limiter.hit("login:email:a", window_seconds=900) == 2
    assert await redis_limiter.attempts("login:email:a") == 2

    # The window is set by the first hit and not extended by later ones.
    ttl = await redis_client.ttl("ratelimit:login:email:a")
    assert 0 < ttl <= 900

    await redis_limiter.reset("login:email:a")
    assert await redis_limiter.attempts("login:email:a") == 0


async def test_session_store(redis_sessions: RedisSessionStore, redis_client: redis.Redis) -> None:
    await redis_sessions.save(1, "phone", "t1", ttl_seconds=600)
    await redis_sessions.save(1, "laptop", "t2", ttl_seconds=600)
    await redis_sessions.save(2, "phone", "t3", ttl_seconds=600)

    assert await redis_sessions.current_token(1, "phone") == "t1"
    assert 0 < await redis_client.ttl("session:1:phone") <= 600

    await redis_sessions.revoke(1, "phone")
    assert await redis_sessions.current_token(1, "phone") is None
    assert await redis_sessions.current_token(1, "laptop") == "t2"

    await redis_sessions.revoke_all(1)
    assert await redis_sessions.current_token(1, "laptop") is None
    assert await redis_sessions.current_token(2, "phone") == "t3"  # other users untouched


async def test_eviction_guard_reads_real_policy(redis_client: redis.Redis) -> None:
    original = (await redis_client.config_get("maxmemory-policy"))["maxmemory-policy"]
    try:
        await redis_client.config_set("maxmemory-policy", "allkeys-lru")
        assert await warn_if_evicting(redis_client, "test") == "allkeys-lru"
        await redis_client.config_set("maxmemory-policy", "noeviction")
        assert await warn_if_evicting(redis_client, "test") == "noeviction"
    finally:
        await redis_client.config_set("maxmemory-policy", original)
