"""Turn database constraint violations into domain errors."""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError

from app.domain.exceptions import (
    AlreadyExistsError,
    DomainError,
    RoomUnavailableError,
    ValidationError,
)

UNIQUE_VIOLATION = "23505"
FOREIGN_KEY_VIOLATION = "23503"
CHECK_VIOLATION = "23514"
EXCLUSION_VIOLATION = "23P01"


def sqlstate(exc: IntegrityError) -> str | None:
    """SQLSTATE code of the driver error (asyncpg exposes it as `sqlstate`)."""
    original = exc.orig
    for attr in ("sqlstate", "pgcode"):
        code = getattr(original, attr, None)
        if isinstance(code, str):
            return code
    cause = getattr(original, "__cause__", None)
    code = getattr(cause, "sqlstate", None)
    return code if isinstance(code, str) else None


def to_domain_error(exc: IntegrityError) -> DomainError:
    code = sqlstate(exc)
    if code == EXCLUSION_VIOLATION:
        return RoomUnavailableError("Room is already booked for these dates")
    if code == CHECK_VIOLATION:
        return ValidationError("Data violates a business rule")
    if code == FOREIGN_KEY_VIOLATION:
        return ValidationError("Referenced record does not exist")
    return AlreadyExistsError("Record conflicts with existing data")
