from __future__ import annotations

from app.application.dto import BookingQuote, BookingRequest, Page, Pagination
from app.application.outbox import BOOKING_CONFIRMED, OutboxMessage
from app.application.ports import BookingUnitOfWork, Clock
from app.domain.entities import Booking, Room, StayPeriod, User
from app.domain.exceptions import NotFoundError, RoomUnavailableError


class BookingService:
    def __init__(self, uow: BookingUnitOfWork, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    def _period(self, request: BookingRequest) -> StayPeriod:
        period = StayPeriod(request.date_from, request.date_to)
        period.ensure_not_in_past(self._clock.today())
        return period

    async def quote(self, request: BookingRequest) -> BookingQuote:
        """Calculate the price of a stay without booking it."""
        period = self._period(request)
        async with self._uow as uow:
            room = await uow.rooms.get(request.room_id)
        if room is None:
            raise NotFoundError("Room not found")
        return BookingQuote(
            room_id=request.room_id,
            date_from=period.date_from,
            date_to=period.date_to,
            total_days=period.nights,
            total_price=room.price_for(period),
        )

    async def list_for_user(self, user_id: int, page: Pagination) -> Page[Booking]:
        async with self._uow as uow:
            return await uow.bookings.list_by_user(user_id, page)

    async def create(self, user_id: int, request: BookingRequest) -> Booking:
        period = self._period(request)
        async with self._uow as uow:
            # Lock the room row so concurrent bookings of it are serialized.
            room = await uow.rooms.get(request.room_id, for_update=True)
            if room is None:
                raise NotFoundError("Room not found")
            if await uow.bookings.has_overlap(request.room_id, period):
                raise RoomUnavailableError("Room is already booked for these dates")

            user = await uow.users.get(user_id, for_update=True)
            if user is None:
                raise NotFoundError("User not found")

            booking, charged_user = Booking.create(room=room, guest=user, period=period)
            booking = await uow.bookings.add(booking)
            await uow.users.update(charged_user)
            # Saved in the same transaction: the email goes out only if the booking does.
            await uow.outbox.add(self._confirmation(booking, room, charged_user))
            await uow.commit()
        return booking

    def _confirmation(self, booking: Booking, room: Room, guest: User) -> OutboxMessage:
        return OutboxMessage(
            topic=BOOKING_CONFIRMED,
            payload={
                "email": guest.email,
                "booking_id": booking.require_id(),
                "room_number": room.room_number,
                "date_from": booking.date_from.isoformat(),
                "date_to": booking.date_to.isoformat(),
                "total_price": booking.total_price,
            },
            created_at=self._clock.now(),
        )

    async def cancel(self, user_id: int, booking_id: int) -> Booking:
        async with self._uow as uow:
            booking = await uow.bookings.get(booking_id, for_update=True)
            # Do not reveal other users' bookings.
            if booking is None or not booking.is_owned_by(user_id):
                raise NotFoundError("Booking not found")

            user = await uow.users.get(user_id, for_update=True)
            if user is None:
                raise NotFoundError("User not found")

            cancelled, refunded_user = booking.cancel(user, today=self._clock.today())
            await uow.bookings.update(cancelled)
            await uow.users.update(refunded_user)
            await uow.commit()
        return cancelled
