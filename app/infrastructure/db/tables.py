"""SQLModel table definitions. Only the infrastructure layer knows about them."""

from datetime import date

from sqlmodel import Field, SQLModel


class UserTable(SQLModel, table=True):
    __tablename__ = "users"

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    surname: str = Field(index=True)
    patronymic: str
    email: str = Field(index=True, unique=True)
    hashed_password: str
    is_superuser: bool = False
    points: int


class HotelTable(SQLModel, table=True):
    __tablename__ = "hotels"

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True)
    country: str = Field(index=True)
    city: str = Field(index=True)
    address: str
    grade: int = Field(index=True)
    restaurant: bool
    gym: bool
    is_active: bool = True
    owner_id: int = Field(foreign_key="users.id", index=True)


class RoomTable(SQLModel, table=True):
    __tablename__ = "rooms"

    id: int | None = Field(default=None, primary_key=True)
    hotel_id: int = Field(foreign_key="hotels.id", index=True)
    room_number: str
    adults: int
    children: int = 0
    bed: str
    price: int = Field(index=True)
    is_active: bool = True


class BookingTable(SQLModel, table=True):
    __tablename__ = "bookings"

    id: int | None = Field(default=None, primary_key=True)
    room_id: int = Field(foreign_key="rooms.id", index=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    date_from: date
    date_to: date
    total_days: int
    total_price: int
    is_active: bool = True
