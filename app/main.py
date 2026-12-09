from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.presentation.api.container import Container
from app.presentation.api.errors import register_error_handlers
from app.presentation.api.routers import auth, bookings, hotels, rooms, users


@asynccontextmanager
async def production_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Build real infrastructure (Postgres, Redis, Celery, JWT) for the app."""
    from app.infrastructure.cache.redis_cache import RedisCache
    from app.infrastructure.clock import SystemClock
    from app.infrastructure.config import get_settings
    from app.infrastructure.db.session import create_engine, create_session_factory
    from app.infrastructure.db.uow import SqlUnitOfWork
    from app.infrastructure.notifications.notifier import CeleryBookingNotifier
    from app.infrastructure.security.passwords import Argon2PasswordHasher
    from app.infrastructure.security.tokens import JwtTokenService

    settings = get_settings()
    engine = create_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    cache = RedisCache.from_url(settings.redis_cache_url)
    await cache.ping()

    app.state.container = Container(
        uow_factory=lambda: SqlUnitOfWork(session_factory),
        cache=cache,
        hasher=Argon2PasswordHasher(),
        tokens=JwtTokenService(
            settings.secret_key,
            settings.access_token_minutes,
            settings.refresh_token_days,
        ),
        notifier=CeleryBookingNotifier(),
        clock=SystemClock(),
    )
    try:
        yield
    finally:
        await cache.close()
        await engine.dispose()


def create_app(container: Container | None = None) -> FastAPI:
    """Create the FastAPI app. Pass a container to run without real infrastructure."""
    app = FastAPI(
        title="Booking API",
        version="2.0.0",
        lifespan=None if container else production_lifespan,
    )
    if container is not None:
        app.state.container = container

    register_error_handlers(app)
    for router in (auth.router, users.router, hotels.router, rooms.router, bookings.router):
        app.include_router(router)

    @app.get("/health", tags=["Health"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
