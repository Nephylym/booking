from datetime import date

import pytest

from app.domain.entities import Booking, Hotel, Room, StayPeriod, User
from app.domain.exceptions import InsufficientPointsError, ValidationError


def make_user(points: int = 1000) -> User:
    return User("A", "B", "", "a@example.com", "hash", points=points, id=1)


def make_room(price: int = 100) -> Room:
    return Room(hotel_id=1, room_number="1", adults=2, bed="double", price=price, id=1)


class TestStayPeriod:
    def test_nights(self) -> None:
        assert StayPeriod(date(2030, 1, 1), date(2030, 1, 4)).nights == 3

    @pytest.mark.parametrize("end", [date(2030, 1, 1), date(2029, 12, 31)])
    def test_check_out_must_be_after_check_in(self, end: date) -> None:
        with pytest.raises(ValidationError):
            StayPeriod(date(2030, 1, 1), end)

    @pytest.mark.parametrize(
        ("other", "expected"),
        [
            ((date(2030, 1, 3), date(2030, 1, 6)), True),  # starts inside
            ((date(2029, 12, 30), date(2030, 1, 2)), True),  # ends inside
            ((date(2030, 1, 2), date(2030, 1, 3)), True),  # fully inside
            ((date(2030, 1, 5), date(2030, 1, 8)), False),  # check-in on check-out day
            ((date(2029, 12, 28), date(2030, 1, 1)), False),  # ends on check-in day
        ],
    )
    def test_overlaps(self, other: tuple[date, date], expected: bool) -> None:
        period = StayPeriod(date(2030, 1, 1), date(2030, 1, 5))
        assert period.overlaps(StayPeriod(*other)) is expected

    def test_past_dates_rejected(self) -> None:
        with pytest.raises(ValidationError):
            StayPeriod(date(2030, 1, 1), date(2030, 1, 2)).ensure_not_in_past(date(2030, 1, 2))


class TestUser:
    def test_charge_and_refund(self) -> None:
        user = make_user(points=500)
        user.charge(200)
        assert user.points == 300
        user.refund(200)
        assert user.points == 500

    def test_cannot_charge_more_than_balance(self) -> None:
        user = make_user(points=100)
        with pytest.raises(InsufficientPointsError):
            user.charge(101)
        assert user.points == 100

    def test_negative_amounts_rejected(self) -> None:
        with pytest.raises(ValidationError):
            make_user().charge(-1)
        with pytest.raises(ValidationError):
            make_user().refund(-1)


class TestHotelAndRoom:
    @pytest.mark.parametrize("grade", [0, 6])
    def test_hotel_grade_range(self, grade: int) -> None:
        with pytest.raises(ValidationError):
            Hotel("H", "UA", "Kyiv", "addr", grade, False, False, owner_id=1)

    def test_hotel_ownership(self) -> None:
        hotel = Hotel("H", "UA", "Kyiv", "addr", 3, False, False, owner_id=7)
        assert hotel.is_owned_by(7)
        assert not hotel.is_owned_by(8)

    @pytest.mark.parametrize("kwargs", [{"price": -1}, {"adults": 0}, {"children": -1}])
    def test_room_validation(self, kwargs: dict[str, int]) -> None:
        data = {"hotel_id": 1, "room_number": "1", "adults": 2, "bed": "d", "price": 1}
        with pytest.raises(ValidationError):
            Room(**{**data, **kwargs})

    def test_room_price_for_period(self) -> None:
        period = StayPeriod(date(2030, 1, 1), date(2030, 1, 4))
        assert make_room(price=150).price_for(period) == 450


class TestBooking:
    def test_create_charges_user(self) -> None:
        user = make_user(points=1000)
        period = StayPeriod(date(2030, 1, 1), date(2030, 1, 3))

        booking = Booking.create(make_room(price=100), user, period)

        assert booking.total_days == 2
        assert booking.total_price == 200
        assert user.points == 800

    def test_create_fails_without_points(self) -> None:
        user = make_user(points=50)
        period = StayPeriod(date(2030, 1, 1), date(2030, 1, 3))
        with pytest.raises(InsufficientPointsError):
            Booking.create(make_room(price=100), user, period)

    def test_cancel_refunds_once(self) -> None:
        user = make_user(points=1000)
        period = StayPeriod(date(2030, 1, 1), date(2030, 1, 3))
        booking = Booking.create(make_room(price=100), user, period)

        booking.cancel(user, today=date(2029, 12, 31))

        assert not booking.is_active
        assert user.points == 1000
        with pytest.raises(ValidationError):
            booking.cancel(user, today=date(2029, 12, 31))

    @pytest.mark.parametrize("today", [date(2030, 1, 1), date(2030, 1, 2), date(2030, 2, 1)])
    def test_cannot_cancel_started_or_past_booking(self, today: date) -> None:
        user = make_user(points=1000)
        period = StayPeriod(date(2030, 1, 1), date(2030, 1, 3))
        booking = Booking.create(make_room(price=100), user, period)

        with pytest.raises(ValidationError):
            booking.cancel(user, today=today)
        assert booking.is_active
        assert user.points == 800
