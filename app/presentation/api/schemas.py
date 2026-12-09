"""HTTP request/response schemas. They convert to and from application DTOs."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.application import dto


class ReadModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PageOut[ItemT](ReadModel):
    items: list[ItemT]
    total: int
    limit: int
    offset: int


# ---------- auth & users ----------


class UserRegisterIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    surname: str = Field(min_length=1, max_length=100)
    patronymic: str = Field(default="", max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)

    def to_dto(self) -> dto.RegisterUser:
        return dto.RegisterUser(**self.model_dump())


class UserUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    surname: str | None = Field(default=None, min_length=1, max_length=100)
    patronymic: str | None = Field(default=None, max_length=100)
    email: EmailStr | None = None

    def to_dto(self) -> dto.UpdateUser:
        return dto.UpdateUser(**self.model_dump())


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=128)


class UserOut(ReadModel):
    id: int
    name: str
    surname: str
    patronymic: str
    email: EmailStr
    points: int


class TokenOut(ReadModel):
    access_token: str
    refresh_token: str
    token_type: str


class RefreshTokenIn(BaseModel):
    refresh_token: str


# ---------- hotels ----------


class HotelCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    country: str = Field(min_length=1, max_length=100)
    city: str = Field(min_length=1, max_length=100)
    address: str = Field(min_length=1, max_length=300)
    grade: int = Field(ge=1, le=5)
    restaurant: bool = False
    gym: bool = False

    def to_dto(self) -> dto.CreateHotel:
        return dto.CreateHotel(**self.model_dump())


class HotelUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    address: str | None = Field(default=None, min_length=1, max_length=300)
    grade: int | None = Field(default=None, ge=1, le=5)
    restaurant: bool | None = None
    gym: bool | None = None

    def to_dto(self) -> dto.UpdateHotel:
        return dto.UpdateHotel(**self.model_dump())


class HotelFiltersIn(BaseModel):
    country: str | None = None
    city: str | None = None
    grade: int | None = Field(default=None, ge=1, le=5)
    restaurant: bool | None = None
    gym: bool | None = None

    def to_dto(self) -> dto.HotelFilters:
        return dto.HotelFilters(**self.model_dump())


class HotelOut(ReadModel):
    id: int
    name: str
    country: str
    city: str
    address: str
    grade: int
    restaurant: bool
    gym: bool
    owner_id: int


# ---------- rooms ----------


class RoomCreateIn(BaseModel):
    hotel_id: int
    room_number: str = Field(min_length=1, max_length=20)
    adults: int = Field(ge=1, le=20)
    children: int = Field(default=0, ge=0, le=20)
    bed: str = Field(min_length=1, max_length=50)
    price: int = Field(ge=0)

    def to_dto(self) -> dto.CreateRoom:
        return dto.CreateRoom(**self.model_dump())


class RoomUpdateIn(BaseModel):
    room_number: str | None = Field(default=None, min_length=1, max_length=20)
    adults: int | None = Field(default=None, ge=1, le=20)
    children: int | None = Field(default=None, ge=0, le=20)
    bed: str | None = Field(default=None, min_length=1, max_length=50)
    price: int | None = Field(default=None, ge=0)

    def to_dto(self) -> dto.UpdateRoom:
        return dto.UpdateRoom(**self.model_dump())


class AvailabilityIn(BaseModel):
    date_from: date
    date_to: date
    adults: int = Field(default=1, ge=1, le=20)
    children: int = Field(default=0, ge=0, le=20)
    country: str | None = None
    city: str | None = None
    hotel_id: int | None = None
    min_price: int | None = Field(default=None, ge=0)
    max_price: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def check(self) -> AvailabilityIn:
        if self.date_from >= self.date_to:
            raise ValueError("Check-out date must be after check-in date")
        if (
            self.min_price is not None
            and self.max_price is not None
            and self.min_price > self.max_price
        ):
            raise ValueError("min_price cannot be greater than max_price")
        return self

    def to_dto(self) -> dto.AvailabilityQuery:
        return dto.AvailabilityQuery(**self.model_dump())


class RoomOut(ReadModel):
    id: int
    hotel_id: int
    room_number: str
    adults: int
    children: int
    bed: str
    price: int


class AvailableRoomOut(RoomOut):
    total_days: int
    total_price: int


# ---------- bookings ----------


class BookingIn(BaseModel):
    room_id: int
    date_from: date
    date_to: date

    @model_validator(mode="after")
    def check_dates(self) -> BookingIn:
        if self.date_from >= self.date_to:
            raise ValueError("Check-out date must be after check-in date")
        return self

    def to_dto(self) -> dto.BookingRequest:
        return dto.BookingRequest(**self.model_dump())


class BookingQuoteOut(ReadModel):
    room_id: int
    date_from: date
    date_to: date
    total_days: int
    total_price: int


class BookingOut(BookingQuoteOut):
    id: int
    user_id: int


class BookingCancelOut(BaseModel):
    booking_id: int
    refunded_points: int


class MessageOut(BaseModel):
    detail: str


class HealthOut(BaseModel):
    status: str
    checks: dict[str, str] = Field(default_factory=dict)
