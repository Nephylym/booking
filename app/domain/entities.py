"""Domain entities and value objects.

Plain dataclasses with business rules. No framework or database imports here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app.domain.exceptions import InsufficientPointsError, ValidationError

DEFAULT_USER_POINTS = 10_000


@dataclass(frozen=True, slots=True)
class StayPeriod:
    """A check-in / check-out date range. Check-out day is not a night of stay."""

    date_from: date
    date_to: date

    def __post_init__(self) -> None:
        if self.date_from >= self.date_to:
            raise ValidationError("Check-out date must be after check-in date")

    @property
    def nights(self) -> int:
        return (self.date_to - self.date_from).days

    def overlaps(self, other: StayPeriod) -> bool:
        return self.date_from < other.date_to and other.date_from < self.date_to

    def ensure_not_in_past(self, today: date) -> None:
        if self.date_from < today:
            raise ValidationError("Cannot book dates in the past")


@dataclass(slots=True)
class User:
    name: str
    surname: str
    patronymic: str
    email: str
    hashed_password: str
    is_superuser: bool = False
    points: int = DEFAULT_USER_POINTS
    id: int | None = None

    def charge(self, amount: int) -> None:
        if amount < 0:
            raise ValidationError("Amount must be positive")
        if self.points < amount:
            raise InsufficientPointsError("Not enough points to complete the booking")
        self.points -= amount

    def refund(self, amount: int) -> None:
        if amount < 0:
            raise ValidationError("Amount must be positive")
        self.points += amount


@dataclass(slots=True)
class Hotel:
    name: str
    country: str
    city: str
    address: str
    grade: int
    restaurant: bool
    gym: bool
    owner_id: int
    is_active: bool = True
    id: int | None = None

    def __post_init__(self) -> None:
        if not 1 <= self.grade <= 5:
            raise ValidationError("Hotel grade must be between 1 and 5")

    def is_owned_by(self, user_id: int) -> bool:
        return self.owner_id == user_id


@dataclass(slots=True)
class Room:
    hotel_id: int
    room_number: str
    adults: int
    bed: str
    price: int
    children: int = 0
    is_active: bool = True
    id: int | None = None

    def __post_init__(self) -> None:
        if self.price < 0:
            raise ValidationError("Room price cannot be negative")
        if self.adults < 1:
            raise ValidationError("Room must host at least one adult")
        if self.children < 0:
            raise ValidationError("Number of children cannot be negative")

    def price_for(self, period: StayPeriod) -> int:
        return self.price * period.nights


@dataclass(slots=True)
class Booking:
    room_id: int
    user_id: int
    date_from: date
    date_to: date
    total_days: int
    total_price: int
    is_active: bool = True
    id: int | None = None

    @property
    def period(self) -> StayPeriod:
        return StayPeriod(self.date_from, self.date_to)

    @classmethod
    def create(cls, room: Room, user: User, period: StayPeriod) -> Booking:
        """Create a booking and charge the user. Raises if the user cannot pay."""
        if room.id is None or user.id is None:
            raise ValidationError("Room and user must be persisted before booking")
        price = room.price_for(period)
        user.charge(price)
        return cls(
            room_id=room.id,
            user_id=user.id,
            date_from=period.date_from,
            date_to=period.date_to,
            total_days=period.nights,
            total_price=price,
        )

    def cancel(self, user: User, today: date) -> None:
        """Cancel and refund. Only possible before the check-in day."""
        if not self.is_active:
            raise ValidationError("Booking is already cancelled")
        if self.date_from <= today:
            raise ValidationError("Cannot cancel a booking that has already started")
        self.is_active = False
        user.refund(self.total_price)
