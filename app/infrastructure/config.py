from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings, read from environment variables or a `.env` file."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://booking:booking@localhost:5432/booking"
    redis_cache_url: str = "redis://localhost:6379/0"
    redis_celery_url: str = "redis://localhost:6380/0"
    # Sessions and rate limits are state, not cache: they get their own Redis
    # with maxmemory-policy noeviction.
    redis_state_url: str = "redis://localhost:6381/0"

    secret_key: str = Field(min_length=32)
    access_token_minutes: int = 15
    refresh_token_days: int = 7

    log_level: str = "INFO"

    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    email_sender: str = ""
    smtp_password: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
