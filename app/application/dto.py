"""Input and output data for application services (framework-agnostic)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from typing import Any


def _changes(obj: object) -> dict[str, Any]:
    """Return only the fields that were provided (non-None)."""
    return {k: v for k, v in asdict(obj).items() if v is not None}  # type: ignore[call-overload]


@dataclass(frozen=True, slots=True)
class CurrentUser:
    id: int
    is_superuser: bool = False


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
