"""Interfaces (ports) the application layer depends on.

Infrastructure provides real implementations (Postgres, Redis, Celery, JWT);
tests provide in-memory fakes.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from types import TracebackType
from typing import Any, Protocol, Self

from app.application.dto import AvailabilityQuery, Page, Pagination
from app.application.email_delivery import ClaimResult, OutgoingEmail
from app.application.outbox import OutboxMessage
from app.domain.entities import Booking, Hotel, Room, StayPeriod, User


class UserRepository(Protocol):
    async def add(self, user: User) -> User: ...
    async def get(self, user_id: int, *, for_update: bool = False) -> User | None: ...
    async def get_by_email(self, email: str) -> User | None: ...
    async def update(self, user: User) -> User: ...


class HotelRepository(Protocol):
    async def add(self, hotel: Hotel) -> Hotel: ...
    async def get(self, hotel_id: int) -> Hotel | None: ...
    async def get_by_name(self, name: str) -> Hotel | None: ...
    async def search(self, filters: dict[str, Any], page: Pagination) -> Page[Hotel]: ...
    async def list_by_owner(self, owner_id: int, page: Pagination) -> Page[Hotel]: ...
    async def update(self, hotel: Hotel) -> Hotel: ...


class RoomRepository(Protocol):
    async def add(self, room: Room) -> Room: ...
    async def get(self, room_id: int, *, for_update: bool = False) -> Room | None: ...
    async def list_by_hotel(self, hotel_id: int, page: Pagination) -> Page[Room]: ...
    async def deactivate_by_hotel(self, hotel_id: int) -> None: ...
    async def search_available(self, query: AvailabilityQuery, page: Pagination) -> Page[Room]: ...
    async def update(self, room: Room) -> Room: ...


class BookingRepository(Protocol):
    async def add(self, booking: Booking) -> Booking: ...
    async def get(self, booking_id: int, *, for_update: bool = False) -> Booking | None: ...
    async def list_by_user(self, user_id: int, page: Pagination) -> Page[Booking]: ...
    async def has_overlap(self, room_id: int, period: StayPeriod) -> bool: ...
    async def update(self, booking: Booking) -> Booking: ...


class OutboxRepository(Protocol):
    async def add(self, message: OutboxMessage) -> OutboxMessage: ...
    async def fetch_pending(self, limit: int, max_attempts: int) -> list[OutboxMessage]:
        """Oldest undelivered messages, locked so concurrent relays skip them."""
        ...

    async def update(self, message: OutboxMessage) -> OutboxMessage: ...
    async def update_many(self, messages: Sequence[OutboxMessage]) -> None:
        """Write a batch of already-saved messages at once."""
        ...


class Transaction(Protocol):
    """One database transaction. Uncommitted changes are rolled back on exit."""

    async def __aenter__(self) -> Self: ...
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...
    async def commit(self) -> None: ...
    async def rollback(self) -> None: ...


# Each service sees only the repositories it needs (Interface Segregation).
# One SqlUnitOfWork satisfies all of them.


class UsersUnitOfWork(Transaction, Protocol):
    users: UserRepository


class CatalogUnitOfWork(Transaction, Protocol):
    hotels: HotelRepository
    rooms: RoomRepository


class BookingUnitOfWork(Transaction, Protocol):
    users: UserRepository
    rooms: RoomRepository
    bookings: BookingRepository
    outbox: OutboxRepository


class OutboxUnitOfWork(Transaction, Protocol):
    outbox: OutboxRepository


class UnitOfWork(UsersUnitOfWork, CatalogUnitOfWork, BookingUnitOfWork, OutboxUnitOfWork, Protocol):
    """Everything at once; used only where dependencies are wired together."""


class Cache(Protocol):
    async def get(self, key: str) -> Any | None: ...
    async def set(self, key: str, value: Any, ttl_seconds: int) -> None: ...
    async def delete(self, key: str) -> None: ...
    async def delete_prefix(self, prefix: str) -> None: ...


class SessionStore(Protocol):
    """Login sessions: for each session, the id of its only valid refresh token.

    This is state, not cache: it must live in storage that does not evict keys.
    """

    async def current_token(self, user_id: int, session_id: str) -> str | None: ...
    async def save(
        self, user_id: int, session_id: str, token_id: str, ttl_seconds: int
    ) -> None: ...
    async def revoke(self, user_id: int, session_id: str) -> None: ...
    async def revoke_all(self, user_id: int) -> None: ...


class CatalogInvalidator(Protocol):
    """Told by write services when catalog data changed, so readers can drop stale copies."""

    async def hotel_changed(self, hotel_id: int) -> None: ...
    async def hotel_added(self) -> None: ...
    async def rooms_changed(self, hotel_id: int) -> None: ...


class RateLimiter(Protocol):
    """Counts attempts per key inside a time window."""

    async def attempts(self, key: str) -> int: ...
    async def hit(self, key: str, window_seconds: int) -> int: ...
    async def reset(self, key: str) -> None: ...


class PasswordHasher(Protocol):
    async def hash(self, password: str) -> str: ...
    async def verify(self, password: str, hashed_password: str) -> bool: ...


class TokenService(Protocol):
    access_ttl_seconds: int
    refresh_ttl_seconds: int

    def create_access_token(self, user_id: int, is_superuser: bool, session_id: str) -> str: ...
    def create_refresh_token(self, user_id: int, session_id: str, token_id: str) -> str: ...
    def decode(self, token: str, expected_type: str) -> dict[str, Any]:
        """Return the payload or raise AuthenticationError."""
        ...


class BookingNotifier(Protocol):
    async def booking_confirmed(
        self,
        *,
        email: str,
        booking_id: int,
        room_number: str,
        date_from: date,
        date_to: date,
        total_price: int,
    ) -> None: ...


class EmailDeliveryLog(Protocol):
    """The email_deliveries table. Every method is atomic on its own and commits."""

    async def claim(
        self, key: str, recipient: str, now: datetime, lease_until: datetime
    ) -> ClaimResult:
        """Claim the key for sending unless it is sent or claimed by a live lease."""
        ...

    async def mark_sent(self, key: str, at: datetime) -> None: ...
    async def mark_failed(self, key: str, error: str, at: datetime) -> None: ...


class EmailSender(Protocol):
    async def send(self, email: OutgoingEmail) -> None: ...


class Clock(Protocol):
    def today(self) -> date: ...
    def now(self) -> datetime:
        """Current time, timezone-aware (UTC)."""
        ...
