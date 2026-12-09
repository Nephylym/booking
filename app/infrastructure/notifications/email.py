"""Email building and sending. Pure functions so they can be tested without SMTP."""

from __future__ import annotations

import smtplib
from email.message import EmailMessage


def build_booking_email(
    *,
    sender: str,
    recipient: str,
    booking_id: int,
    room_number: str,
    date_from: str,
    date_to: str,
    total_price: int,
) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = f"Booking #{booking_id} confirmed"
    message.set_content(
        "Hello!\n\n"
        f"Your booking of room {room_number} from {date_from} to {date_to} "
        "has been confirmed.\n"
        f"{total_price} points were charged from your balance.\n\n"
        "We look forward to seeing you!\n"
    )
    return message


def send_email(message: EmailMessage, *, host: str, port: int, user: str, password: str) -> None:
    with smtplib.SMTP(host, port, timeout=30) as server:
        server.starttls()
        server.login(user, password)
        server.send_message(message)
