"""Domain-level errors.

The domain and application layers raise these errors and know nothing about HTTP.
The presentation layer maps them to HTTP responses.
"""


class DomainError(Exception):
    """Base class for all business errors."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFoundError(DomainError):
    """A requested entity does not exist (or is not visible to the caller)."""


class AlreadyExistsError(DomainError):
    """An entity violates a uniqueness rule."""


class PermissionDeniedError(DomainError):
    """The caller is not allowed to perform the action."""


class AuthenticationError(DomainError):
    """Credentials or tokens are missing, wrong or expired."""


class ValidationError(DomainError):
    """Input breaks a business rule."""


class RoomUnavailableError(DomainError):
    """The room is already booked for the requested dates."""


class InsufficientPointsError(DomainError):
    """The user does not have enough points to pay for a booking."""


class TooManyRequestsError(DomainError):
    """The caller made too many attempts; try again later."""

    def __init__(self, message: str, retry_after_seconds: int) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds
