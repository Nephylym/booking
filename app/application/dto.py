"""Input and output data for application services (framework-agnostic)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

from app.domain.exceptions import ValidationError

MAX_PAGE_SIZE = 100


def _changes(obj: object) -> dict[str, Any]:
    """Return only the fields that were provided (non-None)."""
    return {k: v for k, v in asdict(obj).items() if v is not None}  # type: ignore[call-overload]


@dataclass(frozen=True, slots=True)
class CurrentUser:
    id: int
    is_superuser: bool = False
    session_id: str | None = None


@dataclass(frozen=True, slots=True)
class TokenPair:
    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # noqa: S105  (OAuth2 token type, not a secret)


@dataclass(frozen=True, slots=True)
class RegisterUser:
    name: str
    surname: str
    patronymic: str
    email: str
    password: str


@dataclass(frozen=True, slots=True)
class UpdateUser:
    name: str | None = None
    surname: str | None = None
    patronymic: str | None = None
    email: str | None = None

    def changes(self) -> dict[str, Any]:
        return _changes(self)


@dataclass(frozen=True, slots=True)
class CreateHotel:
    name: str
    country: str
    city: str
    address: str
    grade: int
    restaurant: bool
    gym: bool


@dataclass(frozen=True, slots=True)
class UpdateHotel:
    name: str | None = None
    address: str | None = None
    grade: int | None = None
    restaurant: bool | None = None
    gym: bool | None = None

    def changes(self) -> dict[str, Any]:
        return _changes(self)


@dataclass(frozen=True, slots=True)
class HotelFilters:
    country: str | None = None
    city: str | None = None
    grade: int | None = None
    restaurant: bool | None = None
    gym: bool | None = None

    def active(self) -> dict[str, Any]:
        return _changes(self)


@dataclass(frozen=True, slots=True)
class CreateRoom:
    hotel_id: int
    room_number: str
    adults: int
    bed: str
    price: int
    children: int = 0


@dataclass(frozen=True, slots=True)
class UpdateRoom:
    room_number: str | None = None
    adults: int | None = None
    children: int | None = None
    bed: str | None = None
    price: int | None = None

    def changes(self) -> dict[str, Any]:
        return _changes(self)


@dataclass(frozen=True, slots=True)
class BookingRequest:
    room_id: int
    date_from: date
    date_to: date


@dataclass(frozen=True, slots=True)
class BookingQuote:
    room_id: int
    date_from: date
    date_to: date
    total_days: int
    total_price: int


@dataclass(frozen=True, slots=True)
class Pagination:
    limit: int = 20
    offset: int = 0

    def __post_init__(self) -> None:
        if not 1 <= self.limit <= MAX_PAGE_SIZE:
            raise ValidationError(f"limit must be between 1 and {MAX_PAGE_SIZE}")
        if self.offset < 0:
            raise ValidationError("offset cannot be negative")


@dataclass(frozen=True, slots=True)
class Page[T]:
    items: list[T]
    total: int
    limit: int
    offset: int

    @classmethod
    def of(cls, items: list[T], total: int, pagination: Pagination) -> Page[T]:
        return cls(items=items, total=total, limit=pagination.limit, offset=pagination.offset)


@dataclass(frozen=True, slots=True)
class AvailabilityQuery:
    """Search for rooms that are free for the whole stay and fit the guests."""

    date_from: date
    date_to: date
    adults: int = 1
    children: int = 0
    country: str | None = None
    city: str | None = None
    hotel_id: int | None = None
    min_price: int | None = None
    max_price: int | None = None

    def __post_init__(self) -> None:
        if self.adults < 1 or self.children < 0:
            raise ValidationError("At least one adult is required")
        if (
            self.min_price is not None
            and self.max_price is not None
            and self.min_price > self.max_price
        ):
            raise ValidationError("min_price cannot be greater than max_price")


@dataclass(frozen=True, slots=True)
class AvailableRoom:
    id: int
    hotel_id: int
    room_number: str
    adults: int
    children: int
    bed: str
    price: int
    total_days: int
    total_price: int
