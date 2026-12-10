from dataclasses import FrozenInstanceError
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
    def test_charge_and_refund_return_new_objects(self) -> None:
        user = make_user(points=500)

        charged = user.charge(200)
        refunded = charged.refund(200)

        assert (user.points, charged.points, refunded.points) == (500, 300, 500)

    def test_cannot_charge_more_than_balance(self) -> None:
        with pytest.raises(InsufficientPointsError):
            make_user(points=100).charge(101)

    def test_negative_amounts_rejected(self) -> None:
        with pytest.raises(ValidationError):
            make_user().charge(-1)
        with pytest.raises(ValidationError):
            make_user().refund(-1)

    def test_balance_can_never_be_negative(self) -> None:
        with pytest.raises(ValidationError):
            make_user(points=-1)

    def test_fields_cannot_be_assigned(self) -> None:
        user = make_user()
        with pytest.raises(FrozenInstanceError):
            user.points = -500  # type: ignore[misc]

    def test_profile_update(self) -> None:
        user = make_user().with_profile(name="Mykyta", email="NEW@Example.com")
        assert (user.name, user.surname, user.email) == ("Mykyta", "B", "new@example.com")

    def test_profile_update_validates(self) -> None:
        with pytest.raises(ValidationError):
            make_user().with_profile(name="  ")

    def test_with_id(self) -> None:
        user = User("A", "B", "", "a@example.com", "hash")
        assert user.with_id(7).id == 7
        assert user.id is None
        with pytest.raises(ValidationError):
            user.require_id()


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


class TestHotelAndRoomChanges:
    def test_hotel_details_keep_location_and_owner(self) -> None:
        hotel = Hotel("H", "UA", "Kyiv", "addr", 3, False, False, owner_id=1)
        updated = hotel.with_details(name="New", grade=5)
        assert (updated.name, updated.grade, updated.city, updated.owner_id) == (
            "New",
            5,
            "Kyiv",
            1,
        )
        assert hotel.name == "H"

    def test_hotel_details_are_validated(self) -> None:
        hotel = Hotel("H", "UA", "Kyiv", "addr", 3, False, False, owner_id=1)
        with pytest.raises(ValidationError):
            hotel.with_details(grade=0)

    def test_deactivate(self) -> None:
        hotel = Hotel("H", "UA", "Kyiv", "addr", 3, False, False, owner_id=1)
        assert hotel.deactivate().is_active is False
        assert make_room().deactivate().is_active is False

    def test_room_details_are_validated(self) -> None:
        with pytest.raises(ValidationError):
            make_room().with_details(price=-5)


class TestBooking:
    period = StayPeriod(date(2030, 1, 1), date(2030, 1, 3))

    def test_create_charges_user(self) -> None:
        user = make_user(points=1000)

        booking, charged = Booking.create(make_room(price=100), user, self.period)

        assert booking.total_days == 2
        assert booking.total_price == 200
        assert charged.points == 800
        assert user.points == 1000  # the original object is untouched

    def test_create_fails_without_points(self) -> None:
        with pytest.raises(InsufficientPointsError):
            Booking.create(make_room(price=100), make_user(points=50), self.period)

    def test_create_requires_saved_room_and_user(self) -> None:
        unsaved = Room(hotel_id=1, room_number="1", adults=2, bed="d", price=1)
        with pytest.raises(ValidationError):
            Booking.create(unsaved, make_user(), self.period)

    def test_cancel_refunds_once(self) -> None:
        booking, charged = Booking.create(make_room(price=100), make_user(1000), self.period)

        cancelled, refunded = booking.cancel(charged, today=date(2029, 12, 31))

        assert not cancelled.is_active
        assert refunded.points == 1000
        with pytest.raises(ValidationError):
            cancelled.cancel(refunded, today=date(2029, 12, 31))

    @pytest.mark.parametrize("today", [date(2030, 1, 1), date(2030, 1, 2), date(2030, 2, 1)])
    def test_cannot_cancel_started_or_past_booking(self, today: date) -> None:
        booking, charged = Booking.create(make_room(price=100), make_user(1000), self.period)
        with pytest.raises(ValidationError):
            booking.cancel(charged, today=today)

    def test_refund_goes_only_to_the_guest(self) -> None:
        booking, _ = Booking.create(make_room(price=100), make_user(1000), self.period)
        stranger = User("X", "Y", "", "x@example.com", "h", id=99)
        with pytest.raises(ValidationError):
            booking.cancel(stranger, today=date(2029, 12, 31))

    @pytest.mark.parametrize(
        "kwargs",
        [{"total_days": 5}, {"total_price": -1}, {"date_to": date(2030, 1, 1)}],
    )
    def test_inconsistent_booking_rejected(self, kwargs: dict[str, object]) -> None:
        data: dict[str, object] = {
            "room_id": 1,
            "user_id": 1,
            "date_from": date(2030, 1, 1),
            "date_to": date(2030, 1, 3),
            "total_days": 2,
            "total_price": 200,
        }
        with pytest.raises(ValidationError):
            Booking(**{**data, **kwargs})
