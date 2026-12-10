from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from fastapi.security import OAuth2PasswordRequestForm

from app.presentation.api.dependencies import (
    CurrentUserDep,
    LoginServiceDep,
    SessionServiceDep,
    UserServiceDep,
)
from app.presentation.api.schemas import RefreshTokenIn, TokenOut, UserOut, UserRegisterIn

router = APIRouter(prefix="/auth", tags=["Auth"])


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def register(data: UserRegisterIn, users: UserServiceDep) -> object:
    return await users.register(data.to_dto())


@router.post("/login", response_model=TokenOut)
async def login(
    request: Request,
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    auth: LoginServiceDep,
) -> object:
    """OAuth2 password flow: send the email in the `username` field.

    After 5 failed attempts for one email (or 20 from one IP) within 15 minutes,
    login answers 429 until the window ends.
    """
    client_ip = request.client.host if request.client else None
    return await auth.login(email=form.username, password=form.password, client_ip=client_ip)


@router.post("/refresh", response_model=TokenOut)
async def refresh(data: RefreshTokenIn, sessions: SessionServiceDep) -> object:
    return await sessions.refresh(data.refresh_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(current_user: CurrentUserDep, sessions: SessionServiceDep) -> None:
    """End the current session: its refresh and access tokens stop working."""
    await sessions.end(current_user)


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_everywhere(current_user: CurrentUserDep, sessions: SessionServiceDep) -> None:
    """End every session of the user, on all devices."""
    await sessions.end_all(current_user.id)
