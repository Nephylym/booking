"""Domain entities and value objects.

Entities are immutable: a change is a method call that checks the business rules
and returns a new object. Nobody can set `user.points = -500` from outside, and
`__post_init__` re-checks every invariant whenever an object is built. No
framework or database imports here.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from typing import Self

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


def _require_text(value: str, field: str) -> None:
    if not value.strip():
        raise ValidationError(f"{field} cannot be empty")


class _Entity:
    """Shared helpers. Subclasses are frozen dataclasses with an optional `id`."""

    __slots__ = ()
    id: int | None

    def with_id(self, entity_id: int) -> Self:
        """Used by repositories once the database has assigned an id."""
        return replace(self, id=entity_id)  # type: ignore[type-var]

    def require_id(self) -> int:
        if self.id is None:
            raise ValidationError(f"{type(self).__name__} must be saved first")
        return self.id


@dataclass(frozen=True, slots=True)
class User(_Entity):
    name: str
    surname: str
    patronymic: str
    email: str
    hashed_password: str
    is_superuser: bool = False
    points: int = DEFAULT_USER_POINTS
    id: int | None = None

    def __post_init__(self) -> None:
        _require_text(self.name, "Name")
        _require_text(self.surname, "Surname")
        _require_text(self.email, "Email")
        if self.points < 0:
            raise ValidationError("Points balance cannot be negative")

    def charge(self, amount: int) -> User:
        if amount < 0:
            raise ValidationError("Amount must be positive")
        if self.points < amount:
            raise InsufficientPointsError("Not enough points to complete the booking")
        return replace(self, points=self.points - amount)

    def refund(self, amount: int) -> User:
        if amount < 0:
            raise ValidationError("Amount must be positive")
        return replace(self, points=self.points + amount)

    def with_profile(
        self,
        *,
        name: str | None = None,
        surname: str | None = None,
        patronymic: str | None = None,
        email: str | None = None,
    ) -> User:
        return replace(
            self,
            name=self.name if name is None else name,
            surname=self.surname if surname is None else surname,
            patronymic=self.patronymic if patronymic is None else patronymic,
            email=self.email if email is None else email.lower(),
        )

    def with_password_hash(self, hashed_password: str) -> User:
        return replace(self, hashed_password=hashed_password)


@dataclass(frozen=True, slots=True)
class Hotel(_Entity):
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
        _require_text(self.name, "Hotel name")
        if not 1 <= self.grade <= 5:
            raise ValidationError("Hotel grade must be between 1 and 5")

    def is_owned_by(self, user_id: int) -> bool:
        return self.owner_id == user_id

    def with_details(
        self,
        *,
        name: str | None = None,
        address: str | None = None,
        grade: int | None = None,
        restaurant: bool | None = None,
        gym: bool | None = None,
    ) -> Hotel:
        """Owner-editable details. Location and owner cannot change."""
        return replace(
            self,
            name=self.name if name is None else name,
            address=self.address if address is None else address,
            grade=self.grade if grade is None else grade,
            restaurant=self.restaurant if restaurant is None else restaurant,
            gym=self.gym if gym is None else gym,
        )

    def deactivate(self) -> Hotel:
        return replace(self, is_active=False)


@dataclass(frozen=True, slots=True)
class Room(_Entity):
    hotel_id: int
    room_number: str
    adults: int
    bed: str
    price: int
    children: int = 0
    is_active: bool = True
    id: int | None = None

    def __post_init__(self) -> None:
        _require_text(self.room_number, "Room number")
        if self.price < 0:
            raise ValidationError("Room price cannot be negative")
        if self.adults < 1:
            raise ValidationError("Room must host at least one adult")
        if self.children < 0:
            raise ValidationError("Number of children cannot be negative")

    def price_for(self, period: StayPeriod) -> int:
        return self.price * period.nights

    def with_details(
        self,
        *,
        room_number: str | None = None,
        adults: int | None = None,
        children: int | None = None,
        bed: str | None = None,
        price: int | None = None,
    ) -> Room:
        """Editable details. A room cannot move to another hotel."""
        return replace(
            self,
            room_number=self.room_number if room_number is None else room_number,
            adults=self.adults if adults is None else adults,
            children=self.children if children is None else children,
            bed=self.bed if bed is None else bed,
            price=self.price if price is None else price,
        )

    def deactivate(self) -> Room:
        return replace(self, is_active=False)


@dataclass(frozen=True, slots=True)
class Booking(_Entity):
    room_id: int
    user_id: int
    date_from: date
    date_to: date
    total_days: int
    total_price: int
    is_active: bool = True
    id: int | None = None

    def __post_init__(self) -> None:
        period = self.period  # validates the dates
        if self.total_days != period.nights:
            raise ValidationError("total_days does not match the stay period")
        if self.total_price < 0:
            raise ValidationError("Booking price cannot be negative")

    @property
    def period(self) -> StayPeriod:
        return StayPeriod(self.date_from, self.date_to)

    def is_owned_by(self, user_id: int) -> bool:
        return self.user_id == user_id

    @classmethod
    def create(cls, room: Room, guest: User, period: StayPeriod) -> tuple[Booking, User]:
        """Book the room and charge the guest.

        Returns the new booking and the guest with the reduced balance; raises if
        the guest cannot pay.
        """
        price = room.price_for(period)
        charged = guest.charge(price)
        booking = cls(
            room_id=room.require_id(),
            user_id=guest.require_id(),
            date_from=period.date_from,
            date_to=period.date_to,
            total_days=period.nights,
            total_price=price,
        )
        return booking, charged

    def cancel(self, guest: User, today: date) -> tuple[Booking, User]:
        """Cancel and refund. Only possible before the check-in day."""
        if not self.is_active:
            raise ValidationError("Booking is already cancelled")
        if self.date_from <= today:
            raise ValidationError("Cannot cancel a booking that has already started")
        if guest.id != self.user_id:
            raise ValidationError("Only the guest who made the booking can be refunded")
        return replace(self, is_active=False), guest.refund(self.total_price)
