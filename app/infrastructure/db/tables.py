"""SQLModel table definitions. Only the infrastructure layer knows about them."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import CheckConstraint, Column, DateTime, Index, text
from sqlalchemy.dialects.postgresql import JSONB, ExcludeConstraint
from sqlmodel import Field, SQLModel

SQLModel.metadata.naming_convention = {
    "ix": "ix_%(column_0_label)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
}


class UserTable(SQLModel, table=True):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("points >= 0", name="points_not_negative"),)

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
    __table_args__ = (CheckConstraint("grade BETWEEN 1 AND 5", name="grade_range"),)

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
    __table_args__ = (
        CheckConstraint("price >= 0", name="price_not_negative"),
        CheckConstraint("adults >= 1 AND children >= 0", name="guests_valid"),
    )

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
    __table_args__ = (
        CheckConstraint("date_from < date_to", name="dates_ordered"),
        CheckConstraint("total_days = date_to - date_from", name="total_days_match"),
        CheckConstraint("total_price >= 0", name="price_not_negative"),
        # The database itself refuses two active bookings of one room on
        # overlapping dates, even if application code has a bug.
        ExcludeConstraint(
            ("room_id", "="),
            (text("daterange(date_from, date_to, '[)')"), "&&"),
            name="no_overlapping_bookings",
            using="gist",
            where=text("is_active"),
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    room_id: int = Field(foreign_key="rooms.id", index=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    date_from: date
    date_to: date
    total_days: int
    total_price: int
    is_active: bool = True


class OutboxTable(SQLModel, table=True):
    __tablename__ = "outbox_messages"
    __table_args__ = (
        # The relay only ever scans undelivered messages in id order.
        Index(
            "ix_outbox_messages_pending",
            "id",
            postgresql_where="processed_at IS NULL",
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    topic: str = Field(index=True)
    payload: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    created_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    processed_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    attempts: int = 0
    last_error: str | None = None


class EmailDeliveryTable(SQLModel, table=True):
    """One row per email ever attempted; the unique key makes sending idempotent."""

    __tablename__ = "email_deliveries"
    __table_args__ = (
        CheckConstraint("status IN ('sending', 'sent', 'failed')", name="status_valid"),
        CheckConstraint("status <> 'sent' OR sent_at IS NOT NULL", name="sent_has_time"),
    )

    id: int | None = Field(default=None, primary_key=True)
    idempotency_key: str = Field(unique=True, index=True)
    recipient: str
    status: str
    attempts: int = 0
    lease_until: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    sent_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    last_error: str | None = None
    created_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    updated_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
