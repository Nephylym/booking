from celery import Celery

from app.infrastructure.config import get_settings

settings = get_settings()

celery_app = Celery(
    "booking",
    broker=settings.redis_celery_url,
    backend=settings.redis_celery_url,
    include=["app.infrastructure.notifications.tasks"],
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="Europe/Kyiv",
    enable_utc=True,
)
