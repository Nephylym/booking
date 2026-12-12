"""Integration tests against real PostgreSQL and Redis.

They run only when TEST_DATABASE_URL and TEST_REDIS_URL are set (CI sets them).
Every test starts with empty tables and an empty Redis database.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Callable

import pytest
import redis.asyncio as redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

import app.infrastructure.db.tables  # noqa: F401  (registers tables)
from app.infrastructure.cache.rate_limiter import RedisRateLimiter
from app.infrastructure.cache.redis_cache import RedisCache
from app.infrastructure.cache.session_store import RedisSessionStore
from app.infrastructure.db.session import create_engine, create_session_factory
from app.infrastructure.db.uow import SqlUnitOfWork

DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
REDIS_URL = os.environ.get("TEST_REDIS_URL")

TABLES = ("email_deliveries", "outbox_messages", "bookings", "rooms", "hotels", "users")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    skip = pytest.mark.skip(reason="set TEST_DATABASE_URL and TEST_REDIS_URL to run")
    for item in items:
        if "integration" in item.nodeid:
            item.add_marker(pytest.mark.integration)
            if not (DATABASE_URL and REDIS_URL):
                item.add_marker(skip)


@pytest.fixture(scope="session", autouse=True)
def _schema() -> None:
    """Create tables if migrations have not been applied (CI runs Alembic first)."""
    if not DATABASE_URL:
        return

    async def create() -> None:
        engine = create_engine(DATABASE_URL)
        async with engine.begin() as connection:
            await connection.execute(text("CREATE EXTENSION IF NOT EXISTS btree_gist"))
            await connection.run_sync(SQLModel.metadata.create_all)
        await engine.dispose()

    asyncio.run(create())


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    assert DATABASE_URL
    engine = create_engine(DATABASE_URL)
    async with engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
    yield engine
    await engine.dispose()


@pytest.fixture
def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return create_session_factory(engine)


@pytest.fixture
def sql_uow_factory(
    session_factory: async_sessionmaker[AsyncSession],
) -> Callable[[], SqlUnitOfWork]:
    return lambda: SqlUnitOfWork(session_factory)


@pytest.fixture
async def redis_client() -> AsyncIterator[redis.Redis]:
    assert REDIS_URL
    client = redis.from_url(REDIS_URL, decode_responses=True)
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


@pytest.fixture
def redis_cache(redis_client: redis.Redis) -> RedisCache:
    return RedisCache(redis_client)


@pytest.fixture
def redis_limiter(redis_client: redis.Redis) -> RedisRateLimiter:
    return RedisRateLimiter(redis_client)


@pytest.fixture
def redis_sessions(redis_client: redis.Redis) -> RedisSessionStore:
    return RedisSessionStore(redis_client)
