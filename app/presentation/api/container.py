"""Wires ports to implementations. Tests build a Container with in-memory fakes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from app.application.ports import (
    BookingNotifier,
    Cache,
    Clock,
    PasswordHasher,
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
