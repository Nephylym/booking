"""Email content and SMTP delivery."""

from __future__ import annotations

import asyncio
import smtplib
from email.message import EmailMessage

from app.application.email_delivery import OutgoingEmail, booking_confirmation_key


def booking_confirmation(
    *,
    sender: str,
    recipient: str,
    booking_id: int,
    room_number: str,
    date_from: str,
    date_to: str,
    total_price: int,
) -> OutgoingEmail:
    domain = sender.rpartition("@")[2] or "booking.local"
    return OutgoingEmail(
        idempotency_key=booking_confirmation_key(booking_id),
        recipient=recipient,
        subject=f"Booking #{booking_id} confirmed",
        body=(
            "Hello!\n\n"
            f"Your booking of room {room_number} from {date_from} to {date_to} "
            "has been confirmed.\n"
            f"{total_price} points were charged from your balance.\n\n"
            "We look forward to seeing you!\n"
        ),
        message_id=f"<booking-{booking_id}.confirmation@{domain}>",
    )


def to_mime(email: OutgoingEmail, sender: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = email.recipient
    message["Subject"] = email.subject
    # The same email always carries the same Message-ID.
    message["Message-ID"] = email.message_id
    message.set_content(email.body)
    return message


class SmtpEmailSender:
    def __init__(self, *, host: str, port: int, user: str, password: str) -> None:
        self._host = host
        self._port = port
        self._user = user
        self._password = password

    async def send(self, email: OutgoingEmail) -> None:
        await asyncio.to_thread(self._send_blocking, to_mime(email, self._user))

    def _send_blocking(self, message: EmailMessage) -> None:
        with smtplib.SMTP(self._host, self._port, timeout=30) as server:
            server.starttls()
            server.login(self._user, self._password)
            server.send_message(message)
