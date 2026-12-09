"""Wires ports to implementations. Tests build a Container with in-memory fakes."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from app.application.ports import (
    BookingNotifier,
    Cache,
    Clock,
    PasswordHasher,
    RateLimiter,
    TokenService,
    UnitOfWork,
)


@dataclass
class Container:
    uow_factory: Callable[[], UnitOfWork]
    cache: Cache
    hasher: PasswordHasher
    tokens: TokenService
    notifier: BookingNotifier
    clock: Clock
    rate_limiter: RateLimiter
    # Named dependency checks for /health/ready; each raises if the dependency is down.
    readiness_checks: dict[str, Callable[[], Awaitable[object]]] = field(default_factory=dict)
