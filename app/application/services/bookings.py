from __future__ import annotations

import logging

from app.application.dto import BookingQuote, BookingRequest, Page, Pagination
from app.application.ports import BookingNotifier, Clock, UnitOfWork
from app.domain.entities import Booking, StayPeriod
from app.domain.exceptions import NotFoundError, RoomUnavailableError

logger = logging.getLogger(__name__)


class BookingService:
    def __init__(self, uow: UnitOfWork, notifier: BookingNotifier, clock: Clock) -> None:
        self._uow = uow
        self._notifier = notifier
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

            booking = Booking.create(room=room, user=user, period=period)
            booking = await uow.bookings.add(booking)
            await uow.users.update(user)
            await uow.commit()

        assert booking.id is not None
        try:
            self._notifier.booking_confirmed(
                email=user.email,
                booking_id=booking.id,
                room_number=room.room_number,
                date_from=booking.date_from,
                date_to=booking.date_to,
                total_price=booking.total_price,
            )
        except Exception:  # the booking is saved; a failed email must not undo it
            logger.exception("Failed to queue confirmation for booking %s", booking.id)
        return booking

    async def cancel(self, user_id: int, booking_id: int) -> Booking:
        async with self._uow as uow:
            booking = await uow.bookings.get(booking_id, for_update=True)
            # Do not reveal other users' bookings.
            if booking is None or booking.user_id != user_id:
                raise NotFoundError("Booking not found")

            user = await uow.users.get(user_id, for_update=True)
            if user is None:
                raise NotFoundError("User not found")

            booking.cancel(user, today=self._clock.today())
            await uow.bookings.update(booking)
            await uow.users.update(user)
            await uow.commit()
        return booking
