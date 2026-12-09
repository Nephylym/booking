from datetime import date

import pytest

from app.application.dto import BookingRequest, Pagination
from app.application.services.bookings import BookingService
from app.domain.entities import Room, User
from app.domain.exceptions import (
    InsufficientPointsError,
    NotFoundError,
    RoomUnavailableError,
    ValidationError,
)
from tests.fakes import FakeDatabase, FakeNotifier, FixedClock


def request_for(room: Room, start: int = 10, end: int = 13) -> BookingRequest:
    return BookingRequest(room.id, date(2030, 1, start), date(2030, 1, end))


async def test_quote(booking_service: BookingService, room: Room) -> None:
    quote = await booking_service.quote(request_for(room))
    assert quote.total_days == 3
    assert quote.total_price == 300


async def test_quote_missing_room(booking_service: BookingService) -> None:
    with pytest.raises(NotFoundError):
        await booking_service.quote(BookingRequest(404, date(2030, 1, 10), date(2030, 1, 11)))


async def test_cannot_book_in_the_past(booking_service: BookingService, room: Room) -> None:
    with pytest.raises(ValidationError):
        await booking_service.quote(BookingRequest(room.id, date(2029, 12, 31), date(2030, 1, 2)))


async def test_create_booking_charges_user_and_notifies(
    booking_service: BookingService,
    room: Room,
    other_user: User,
    db: FakeDatabase,
    notifier: FakeNotifier,
) -> None:
    booking = await booking_service.create(other_user.id, request_for(room))

    assert booking.id is not None
    assert booking.total_price == 300
    assert db.users.rows[other_user.id].points == 10_000 - 300
    assert len(notifier.sent) == 1
    assert notifier.sent[0].email == "other@example.com"
    assert notifier.sent[0].booking_id == booking.id


async def test_create_booking_rejects_overlap(
    booking_service: BookingService, room: Room, user: User, other_user: User
) -> None:
    await booking_service.create(user.id, request_for(room, 10, 13))
    with pytest.raises(RoomUnavailableError):
        await booking_service.create(other_user.id, request_for(room, 12, 15))


async def test_back_to_back_bookings_are_allowed(
    booking_service: BookingService, room: Room, user: User
) -> None:
    await booking_service.create(user.id, request_for(room, 10, 13))
    await booking_service.create(user.id, request_for(room, 13, 15))
    assert (await booking_service.list_for_user(user.id, Pagination())).total == 2


async def test_create_booking_without_points_changes_nothing(
    booking_service: BookingService,
    room: Room,
    user: User,
    db: FakeDatabase,
    notifier: FakeNotifier,
) -> None:
    db.users.rows[user.id].points = 100

    with pytest.raises(InsufficientPointsError):
        await booking_service.create(user.id, request_for(room))

    assert db.users.rows[user.id].points == 100
    assert db.bookings.rows == {}
    assert notifier.sent == []


async def test_booking_survives_notification_failure(
    booking_service: BookingService,
    room: Room,
    user: User,
    notifier: FakeNotifier,
    db: FakeDatabase,
) -> None:
    notifier.fail = True
    booking = await booking_service.create(user.id, request_for(room))
    assert booking.id in db.bookings.rows


async def test_cancel_booking_refunds_and_frees_room(
    booking_service: BookingService, room: Room, user: User, db: FakeDatabase
) -> None:
    booking = await booking_service.create(user.id, request_for(room))

    await booking_service.cancel(user.id, booking.id)

    assert db.users.rows[user.id].points == 10_000
    assert (await booking_service.list_for_user(user.id, Pagination())).items == []
    # The same dates can be booked again.
    await booking_service.create(user.id, request_for(room))


async def test_cannot_cancel_someone_elses_booking(
    booking_service: BookingService, room: Room, user: User, other_user: User
) -> None:
    booking = await booking_service.create(user.id, request_for(room))
    with pytest.raises(NotFoundError):
        await booking_service.cancel(other_user.id, booking.id)


async def test_cancel_twice(booking_service: BookingService, room: Room, user: User) -> None:
    booking = await booking_service.create(user.id, request_for(room))
    await booking_service.cancel(user.id, booking.id)
    with pytest.raises(NotFoundError):
        await booking_service.cancel(user.id, booking.id)


async def test_cannot_cancel_after_check_in(
    booking_service: BookingService,
    room: Room,
    user: User,
    clock: FixedClock,
    db: FakeDatabase,
) -> None:
    booking = await booking_service.create(user.id, request_for(room, 10, 13))
    clock.current = date(2030, 1, 10)  # check-in day

    with pytest.raises(ValidationError):
        await booking_service.cancel(user.id, booking.id)

    assert db.bookings.rows[booking.id].is_active is True
    assert db.users.rows[user.id].points == 10_000 - 300


async def test_list_bookings_paginates(
    booking_service: BookingService, room: Room, user: User
) -> None:
    for start in (10, 12, 14):
        await booking_service.create(user.id, request_for(room, start, start + 2))

    page = await booking_service.list_for_user(user.id, Pagination(limit=2, offset=1))

    assert page.total == 3
    assert [b.date_from.day for b in page.items] == [12, 14]
