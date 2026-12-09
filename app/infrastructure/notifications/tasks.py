from app.infrastructure.config import get_settings
from app.infrastructure.notifications.celery_app import celery_app
from app.infrastructure.notifications.email import build_booking_email, send_email


@celery_app.task(
    name="send_booking_email",
    autoretry_for=(OSError,),
    retry_backoff=True,
    max_retries=5,
)
def send_booking_email(
    email: str,
    booking_id: int,
    room_number: str,
    date_from: str,
    date_to: str,
    total_price: int,
) -> None:
    settings = get_settings()
    message = build_booking_email(
        sender=settings.email_sender,
        recipient=email,
        booking_id=booking_id,
        room_number=room_number,
        date_from=date_from,
        date_to=date_to,
        total_price=total_price,
    )
    send_email(
        message,
        host=settings.smtp_host,
        port=settings.smtp_port,
        user=settings.email_sender,
        password=settings.smtp_password,
    )
