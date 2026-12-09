import asyncio
from datetime import date


class CeleryBookingNotifier:
    """Queues a confirmation email; the Celery worker sends it."""

    async def booking_confirmed(
        self,
        *,
        email: str,
        booking_id: int,
        room_number: str,
        date_from: date,
        date_to: date,
        total_price: int,
    ) -> None:
        # Imported lazily so processes that never send email do not configure Celery.
        from app.infrastructure.notifications.tasks import send_booking_email

        # .delay() talks to the broker over the network; keep it off the event loop.
        await asyncio.to_thread(
            send_booking_email.delay,
            email=email,
            booking_id=booking_id,
            room_number=room_number,
            date_from=date_from.isoformat(),
            date_to=date_to.isoformat(),
            total_price=total_price,
        )
