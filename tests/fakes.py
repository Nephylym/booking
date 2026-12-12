"""In-memory implementations of the application ports. No database, Redis or SMTP."""

from __future__ import annotations

import asyncio
import copy
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from types import TracebackType
from typing import Any, Protocol, Self

from app.application.dto import AvailabilityQuery, Page, Pagination
from app.application.email_delivery import ClaimResult, DeliveryStatus, OutgoingEmail
from app.application.outbox import OutboxMessage
from app.application.ports import (
    BookingRepository,
    HotelRepository,
    OutboxRepository,
    RoomRepository,
    UserRepository,
)
from app.domain.entities import Booking, Hotel, Room, StayPeriod, User
from app.domain.exceptions import AuthenticationError, RoomUnavailableError


class _HasId(Protocol):
    @property
    def id(self) -> int | None: ...
    def with_id(self, entity_id: int) -> Self: ...


class _Table[T: _HasId]:
    """Stores copies of entities so tests behave like a real DB (no shared refs)."""

    def __init__(self) -> None:
        self.rows: dict[int, T] = {}
        self._next_id = 1

    def save(self, entity: T) -> T:
        if entity.id is None:
            entity = entity.with_id(self._next_id)
            self._next_id += 1
        assert entity.id is not None
        self.rows[entity.id] = entity  # entities are immutable: no copy needed
        return entity

    def find(self, entity_id: int) -> T | None:
        row = self.rows.get(entity_id)
        return copy.deepcopy(row) if row is not None else None

    def all(self) -> list[T]:
        return [copy.deepcopy(row) for row in self.rows.values()]


def _page[T](items: list[T], page: Pagination) -> Page[T]:
    return Page.of(items[page.offset : page.offset + page.limit], len(items), page)


class FakeDatabase:
    """Shared state for all FakeUnitOfWork instances in a test."""

    def __init__(self) -> None:
        self.users: _Table[User] = _Table()
        self.hotels: _Table[Hotel] = _Table()
        self.rooms: _Table[Room] = _Table()
        self.bookings: _Table[Booking] = _Table()
        self.outbox: _Table[OutboxMessage] = _Table()


class FakeUserRepository:
    def __init__(self, table: _Table[User]) -> None:
        self._t = table

    async def add(self, user: User) -> User:
        return self._t.save(user)

    async def update(self, user: User) -> User:
        return self._t.save(user)

    async def get(self, user_id: int, *, for_update: bool = False) -> User | None:
        return self._t.find(user_id)

    async def get_by_email(self, email: str) -> User | None:
        return next((u for u in self._t.all() if u.email == email), None)


class FakeHotelRepository:
    def __init__(self, table: _Table[Hotel]) -> None:
        self._t = table

    async def add(self, hotel: Hotel) -> Hotel:
        return self._t.save(hotel)

    async def update(self, hotel: Hotel) -> Hotel:
        return self._t.save(hotel)

    async def get(self, hotel_id: int) -> Hotel | None:
        hotel = self._t.find(hotel_id)
        return hotel if hotel and hotel.is_active else None

    async def get_by_name(self, name: str) -> Hotel | None:
        return next((h for h in self._t.all() if h.name == name), None)

    async def search(self, filters: dict[str, Any], page: Pagination) -> Page[Hotel]:
        hotels = [
            h
            for h in self._t.all()
            if h.is_active and all(getattr(h, k) == v for k, v in filters.items())
        ]
        return _page(hotels, page)

    async def list_by_owner(self, owner_id: int, page: Pagination) -> Page[Hotel]:
        return _page([h for h in self._t.all() if h.is_active and h.owner_id == owner_id], page)


class FakeRoomRepository:
    def __init__(
        self, table: _Table[Room], hotels: _Table[Hotel], bookings: _Table[Booking]
    ) -> None:
        self._t = table
        self._hotels = hotels
        self._bookings = bookings

    async def add(self, room: Room) -> Room:
        return self._t.save(room)

    async def update(self, room: Room) -> Room:
        return self._t.save(room)

    async def get(self, room_id: int, *, for_update: bool = False) -> Room | None:
        room = self._t.find(room_id)
        return room if room and room.is_active else None

    async def list_by_hotel(self, hotel_id: int, page: Pagination) -> Page[Room]:
        return _page([r for r in self._t.all() if r.is_active and r.hotel_id == hotel_id], page)

    async def deactivate_by_hotel(self, hotel_id: int) -> None:
        for room in self._t.all():
            if room.hotel_id == hotel_id:
                self._t.save(room.deactivate())

    async def search_available(self, query: AvailabilityQuery, page: Pagination) -> Page[Room]:
        period = StayPeriod(query.date_from, query.date_to)
        hotels = {h.id: h for h in self._hotels.all() if h.is_active}
        busy = {
            b.room_id for b in self._bookings.all() if b.is_active and b.period.overlaps(period)
        }

        def matches(room: Room) -> bool:
            hotel = hotels.get(room.hotel_id)
            return (
                room.is_active
                and hotel is not None
                and room.id not in busy
                and room.adults >= query.adults
                and room.children >= query.children
                and (query.country is None or hotel.country == query.country)
                and (query.city is None or hotel.city == query.city)
                and (query.hotel_id is None or room.hotel_id == query.hotel_id)
                and (query.min_price is None or room.price >= query.min_price)
                and (query.max_price is None or room.price <= query.max_price)
            )

        rooms = sorted(filter(matches, self._t.all()), key=lambda r: (r.price, r.id or 0))
        return _page(rooms, page)


class FakeBookingRepository:
    """Also enforces the database rule that active bookings of a room never overlap."""

    def __init__(self, table: _Table[Booking]) -> None:
        self._t = table

    def _check_no_overlap(self, booking: Booking) -> None:
        clash = any(
            other.id != booking.id
            and other.is_active
            and other.room_id == booking.room_id
            and other.period.overlaps(booking.period)
            for other in self._t.all()
        )
        if booking.is_active and clash:
            raise RoomUnavailableError("Room is already booked for these dates")

    async def add(self, booking: Booking) -> Booking:
        self._check_no_overlap(booking)
        return self._t.save(booking)

    async def update(self, booking: Booking) -> Booking:
        self._check_no_overlap(booking)
        return self._t.save(booking)

    async def get(self, booking_id: int, *, for_update: bool = False) -> Booking | None:
        booking = self._t.find(booking_id)
        return booking if booking and booking.is_active else None

    async def list_by_user(self, user_id: int, page: Pagination) -> Page[Booking]:
        bookings = [b for b in self._t.all() if b.is_active and b.user_id == user_id]
        return _page(sorted(bookings, key=lambda b: (b.date_from, b.id or 0)), page)

    async def has_overlap(self, room_id: int, period: StayPeriod) -> bool:
        return any(
            b.is_active and b.room_id == room_id and b.period.overlaps(period)
            for b in self._t.all()
        )


class FakeOutboxRepository:
    def __init__(self, table: _Table[OutboxMessage]) -> None:
        self._t = table

    async def add(self, message: OutboxMessage) -> OutboxMessage:
        return self._t.save(message)

    async def update(self, message: OutboxMessage) -> OutboxMessage:
        return self._t.save(message)

    async def update_many(self, messages: Sequence[OutboxMessage]) -> None:
        for message in messages:
            self._t.save(message)

    async def fetch_pending(self, limit: int, max_attempts: int) -> list[OutboxMessage]:
        pending = [m for m in self._t.all() if m.processed_at is None and m.attempts < max_attempts]
        return sorted(pending, key=lambda m: m.id or 0)[:limit]


class FakeUnitOfWork:
    """Writes go to a staging copy and reach the shared DB only on commit."""

    def __init__(self, db: FakeDatabase) -> None:
        self._db = db
        self.committed = False

    async def __aenter__(self) -> Self:
        self._staged = copy.deepcopy(self._db)
        self.users: UserRepository = FakeUserRepository(self._staged.users)
        self.hotels: HotelRepository = FakeHotelRepository(self._staged.hotels)
        self.rooms: RoomRepository = FakeRoomRepository(
            self._staged.rooms, self._staged.hotels, self._staged.bookings
        )
        self.bookings: BookingRepository = FakeBookingRepository(self._staged.bookings)
        self.outbox: OutboxRepository = FakeOutboxRepository(self._staged.outbox)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        del self._staged

    async def commit(self) -> None:
        self._db.__dict__.update(copy.deepcopy(self._staged).__dict__)
        self.committed = True

    async def rollback(self) -> None:
        self._staged = copy.deepcopy(self._db)


class FakeCache:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    async def get(self, key: str) -> Any | None:
        raw = self.data.get(key)
        return json.loads(raw) if raw is not None else None

    async def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        # Round-trip through JSON to catch values that Redis could not store.
        self.data[key] = json.dumps(value, default=str)
        self.ttls[key] = ttl_seconds

    async def delete(self, key: str) -> None:
        self.data.pop(key, None)

    async def delete_prefix(self, prefix: str) -> None:
        for key in [k for k in self.data if k.startswith(prefix)]:
            del self.data[key]


class FakeRateLimiter:
    """Counts attempts in memory; `expired()` simulates the window ending."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self.windows: dict[str, int] = {}

    async def attempts(self, key: str) -> int:
        return self.counts.get(key, 0)

    async def hit(self, key: str, window_seconds: int) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        self.windows.setdefault(key, window_seconds)
        return self.counts[key]

    async def reset(self, key: str) -> None:
        self.counts.pop(key, None)
        self.windows.pop(key, None)

    def expire_all(self) -> None:
        self.counts.clear()
        self.windows.clear()


class FakeSessionStore:
    def __init__(self) -> None:
        self.sessions: dict[tuple[int, str], str] = {}
        self.ttls: dict[tuple[int, str], int] = {}

    async def current_token(self, user_id: int, session_id: str) -> str | None:
        return self.sessions.get((user_id, session_id))

    async def save(self, user_id: int, session_id: str, token_id: str, ttl_seconds: int) -> None:
        self.sessions[(user_id, session_id)] = token_id
        self.ttls[(user_id, session_id)] = ttl_seconds

    async def revoke(self, user_id: int, session_id: str) -> None:
        self.sessions.pop((user_id, session_id), None)

    async def revoke_all(self, user_id: int) -> None:
        for key in [k for k in self.sessions if k[0] == user_id]:
            del self.sessions[key]


@dataclass
class DeliveryRecord:
    recipient: str
    status: DeliveryStatus
    attempts: int
    lease_until: datetime | None
    sent_at: datetime | None = None
    last_error: str | None = None


class FakeEmailDeliveryLog:
    """Same rules as the SQL claim statement, kept in a dict."""

    def __init__(self) -> None:
        self.records: dict[str, DeliveryRecord] = {}

    async def claim(
        self, key: str, recipient: str, now: datetime, lease_until: datetime
    ) -> ClaimResult:
        record = self.records.get(key)
        if record is None:
            self.records[key] = DeliveryRecord(recipient, DeliveryStatus.SENDING, 1, lease_until)
            return ClaimResult.CLAIMED
        if record.status is DeliveryStatus.SENT:
            return ClaimResult.ALREADY_SENT
        lease_over = record.lease_until is not None and record.lease_until < now
        if record.status is DeliveryStatus.FAILED or lease_over:
            record.status = DeliveryStatus.SENDING
            record.attempts += 1
            record.lease_until = lease_until
            return ClaimResult.CLAIMED
        return ClaimResult.IN_PROGRESS

    async def mark_sent(self, key: str, at: datetime) -> None:
        record = self.records[key]
        if record.status is DeliveryStatus.SENDING:
            record.status, record.sent_at, record.lease_until = DeliveryStatus.SENT, at, None

    async def mark_failed(self, key: str, error: str, at: datetime) -> None:
        record = self.records[key]
        if record.status is DeliveryStatus.SENDING:
            record.status, record.last_error, record.lease_until = (
                DeliveryStatus.FAILED,
                error,
                None,
            )


@dataclass
class FakeEmailSender:
    sent: list[OutgoingEmail] = field(default_factory=list)
    fail: bool = False
    delay: float = 0.0  # > 0 lets concurrent tasks interleave, like a real SMTP call

    async def send(self, email: OutgoingEmail) -> None:
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail:
            raise ConnectionError("SMTP server is down")
        self.sent.append(email)


class FakePasswordHasher:
    async def hash(self, password: str) -> str:
        return f"hashed:{password}"

    async def verify(self, password: str, hashed_password: str) -> bool:
        return hashed_password == f"hashed:{password}"


class FakeTokenService:
    """Opaque tokens (`tok-1`, `tok-2`, ...) mapped to their payloads."""

    access_ttl_seconds = 900
    refresh_ttl_seconds = 604_800

    def __init__(self) -> None:
        self.issued: dict[str, dict[str, Any]] = {}

    def _issue(self, payload: dict[str, Any]) -> str:
        token = f"tok-{len(self.issued) + 1}"
        self.issued[token] = payload
        return token

    def create_access_token(self, user_id: int, is_superuser: bool, session_id: str) -> str:
        return self._issue(
            {"sub": str(user_id), "superuser": is_superuser, "sid": session_id, "type": "access"}
        )

    def create_refresh_token(self, user_id: int, session_id: str, token_id: str) -> str:
        return self._issue(
            {"sub": str(user_id), "sid": session_id, "jti": token_id, "type": "refresh"}
        )

    def decode(self, token: str, expected_type: str) -> dict[str, Any]:
        payload = self.issued.get(token)
        if payload is None or payload["type"] != expected_type:
            raise AuthenticationError("Could not validate credentials")
        return dict(payload)


@dataclass
class SentNotification:
    email: str
    booking_id: int
    room_number: str
    date_from: date
    date_to: date
    total_price: int


@dataclass
class FakeNotifier:
    sent: list[SentNotification] = field(default_factory=list)
    fail: bool = False

    async def booking_confirmed(self, **kwargs: Any) -> None:
        if self.fail:
            raise ConnectionError("broker is down")
        self.sent.append(SentNotification(**kwargs))


@dataclass
class FixedClock:
    current: date = date(2030, 1, 1)

    def today(self) -> date:
        return self.current

    def now(self) -> datetime:
        return datetime.combine(self.current, time(12, 0), tzinfo=UTC)
