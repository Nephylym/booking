from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from app.domain.exceptions import (
    AlreadyExistsError,
    AuthenticationError,
    DomainError,
    InsufficientPointsError,
    NotFoundError,
    PermissionDeniedError,
    RoomUnavailableError,
    TooManyRequestsError,
    ValidationError,
)

STATUS_BY_ERROR: dict[type[DomainError], int] = {
    NotFoundError: status.HTTP_404_NOT_FOUND,
    AlreadyExistsError: status.HTTP_409_CONFLICT,
    RoomUnavailableError: status.HTTP_409_CONFLICT,
    PermissionDeniedError: status.HTTP_403_FORBIDDEN,
    AuthenticationError: status.HTTP_401_UNAUTHORIZED,
    InsufficientPointsError: status.HTTP_402_PAYMENT_REQUIRED,
    ValidationError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    TooManyRequestsError: status.HTTP_429_TOO_MANY_REQUESTS,
}


async def domain_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DomainError)
    status_code = next(
        (code for err, code in STATUS_BY_ERROR.items() if isinstance(exc, err)),
        status.HTTP_400_BAD_REQUEST,
    )
    headers: dict[str, str] | None = None
    if isinstance(exc, AuthenticationError):
        headers = {"WWW-Authenticate": "Bearer"}
    elif isinstance(exc, TooManyRequestsError):
        headers = {"Retry-After": str(exc.retry_after_seconds)}
    return JSONResponse({"detail": exc.message}, status_code=status_code, headers=headers)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(DomainError, domain_error_handler)
