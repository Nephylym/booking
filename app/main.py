from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.presentation.api.container import Container
from app.presentation.api.errors import register_error_handlers
from app.presentation.api.metrics import HttpMetrics, register_metrics_endpoint
from app.presentation.api.middleware import register_request_middleware
from app.presentation.api.routers import auth, bookings, health, hotels, rooms, users


@asynccontextmanager
async def production_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Build real infrastructure (Postgres, Redis, Celery, JWT) for the app."""
    from app.infrastructure.cache.eviction_guard import warn_if_evicting
    from app.infrastructure.cache.rate_limiter import RedisRateLimiter
    from app.infrastructure.cache.redis_cache import RedisCache
    from app.infrastructure.cache.session_store import RedisSessionStore
    from app.infrastructure.clock import SystemClock
    from app.infrastructure.config import get_settings
    from app.infrastructure.db.session import (
        create_engine,
        create_session_factory,
        ping_database,
    )
    from app.infrastructure.db.uow import SqlUnitOfWork
    from app.infrastructure.logging import configure_logging
    from app.infrastructure.security.passwords import Argon2PasswordHasher
    from app.infrastructure.security.tokens import JwtTokenService

    settings = get_settings()
    configure_logging(settings.log_level)
    engine = create_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    cache = RedisCache.from_url(settings.redis_cache_url)
    state = RedisCache.from_url(settings.redis_state_url)  # separate, no eviction
    await cache.ping()
    await state.ping()
    await warn_if_evicting(state.client, "state")

    app.state.container = Container(
        uow_factory=lambda: SqlUnitOfWork(session_factory),
        cache=cache,
        hasher=Argon2PasswordHasher(),
        tokens=JwtTokenService(
            settings.secret_key,
            settings.access_token_minutes,
            settings.refresh_token_days,
        ),
        clock=SystemClock(),
        rate_limiter=RedisRateLimiter(state.client),
        session_store=RedisSessionStore(state.client),
        readiness_checks={
            "database": lambda: ping_database(engine),
            "redis_cache": cache.ping,
            "redis_state": state.ping,
        },
    )
    try:
        yield
    finally:
        await cache.close()
        await state.close()
        await engine.dispose()


def create_app(container: Container | None = None) -> FastAPI:
    """Create the FastAPI app. Pass a container to run without real infrastructure."""
    app = FastAPI(
        title="Booking API",
        version="2.2.0",
        lifespan=None if container else production_lifespan,
    )
    if container is not None:
        app.state.container = container

    register_error_handlers(app)
    metrics = HttpMetrics()
    app.state.metrics = metrics
    register_request_middleware(app, metrics)
    register_metrics_endpoint(app, metrics)
    for module in (health, auth, users, hotels, rooms, bookings):
        app.include_router(module.router)

    return app
