from __future__ import annotations

import asyncio
from typing import Any

from app.application.email_delivery import DeliveryInProgressError, OutgoingEmail
from app.application.services.email_delivery import DeliveryOutcome, EmailDeliveryService
from app.infrastructure.clock import SystemClock
from app.infrastructure.config import get_settings
from app.infrastructure.db.email_deliveries import SqlEmailDeliveryLog
from app.infrastructure.db.session import create_engine, create_session_factory
from app.infrastructure.notifications.celery_app import celery_app
from app.infrastructure.notifications.email import SmtpEmailSender, booking_confirmation


async def deliver(email: OutgoingEmail) -> DeliveryOutcome:
    settings = get_settings()
    # Each task runs in its own asyncio.run(), so connections must not be pooled.
    engine = create_engine(settings.database_url, pooled=False)
    try:
        service = EmailDeliveryService(
            SqlEmailDeliveryLog(create_session_factory(engine)),
            SmtpEmailSender(
                host=settings.smtp_host,
                port=settings.smtp_port,
                user=settings.email_sender,
                password=settings.smtp_password,
            ),
            SystemClock(),
        )
        return await service.deliver(email)
    finally:
        await engine.dispose()


@celery_app.task(
    bind=True,
    name="send_booking_email",
    autoretry_for=(OSError,),
    retry_backoff=True,
    max_retries=5,
    acks_late=True,
)
def send_booking_email(
    self: Any,
    email: str,
    booking_id: int,
    room_number: str,
    date_from: str,
    date_to: str,
    total_price: int,
) -> str:
    message = booking_confirmation(
        sender=get_settings().email_sender,
        recipient=email,
        booking_id=booking_id,
        room_number=room_number,
        date_from=date_from,
        date_to=date_to,
        total_price=total_price,
    )
    try:
        outcome = asyncio.run(deliver(message))
    except DeliveryInProgressError as exc:
        # Someone else holds the claim. Come back after their lease: by then the
        # email is either sent (we skip it) or free to claim again.
        raise self.retry(exc=exc, countdown=exc.retry_after_seconds) from exc
    return outcome.reason
