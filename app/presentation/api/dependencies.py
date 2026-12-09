from __future__ import annotations

from typing import Annotated, cast

from fastapi import Depends, Query, Request
from fastapi.security import OAuth2PasswordBearer

from app.application.dto import MAX_PAGE_SIZE, CurrentUser, Pagination
from app.application.services.auth import AuthService
from app.application.services.bookings import BookingService
from app.application.services.hotels import HotelService
from app.application.services.rooms import RoomService
from app.application.services.users import UserService
from app.presentation.api.container import Container

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")


def get_container(request: Request) -> Container:
    return cast(Container, request.app.state.container)


ContainerDep = Annotated[Container, Depends(get_container)]


def get_auth_service(c: ContainerDep) -> AuthService:
    return AuthService(c.uow_factory(), c.hasher, c.tokens, c.cache, c.rate_limiter)


def get_user_service(c: ContainerDep) -> UserService:
    return UserService(c.uow_factory(), c.hasher)


def get_hotel_service(c: ContainerDep) -> HotelService:
    return HotelService(c.uow_factory(), c.cache)


def get_room_service(c: ContainerDep) -> RoomService:
    return RoomService(c.uow_factory(), c.cache, c.clock)


def get_booking_service(c: ContainerDep) -> BookingService:
    return BookingService(c.uow_factory(), c.notifier, c.clock)


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]
UserServiceDep = Annotated[UserService, Depends(get_user_service)]
HotelServiceDep = Annotated[HotelService, Depends(get_hotel_service)]
RoomServiceDep = Annotated[RoomService, Depends(get_room_service)]
BookingServiceDep = Annotated[BookingService, Depends(get_booking_service)]


def get_current_user(
    token: Annotated[str, Depends(oauth2_scheme)], auth: AuthServiceDep
) -> CurrentUser:
    return auth.authenticate(token)


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]


def get_pagination(
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Pagination:
    return Pagination(limit=limit, offset=offset)


PaginationDep = Annotated[Pagination, Depends(get_pagination)]
