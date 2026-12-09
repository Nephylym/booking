from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from fastapi.security import OAuth2PasswordRequestForm

from app.presentation.api.dependencies import AuthServiceDep, CurrentUserDep
from app.presentation.api.schemas import RefreshTokenIn, TokenOut, UserOut, UserRegisterIn

router = APIRouter(prefix="/auth", tags=["Auth"])


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def register(data: UserRegisterIn, auth: AuthServiceDep) -> object:
    return await auth.register(data.to_dto())


@router.post("/login", response_model=TokenOut)
async def login(
    request: Request,
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    auth: AuthServiceDep,
) -> object:
    """OAuth2 password flow: send the email in the `username` field.

    After 5 failed attempts for one email (or 20 from one IP) within 15 minutes,
    login answers 429 until the window ends.
    """
    client_ip = request.client.host if request.client else None
    return await auth.login(email=form.username, password=form.password, client_ip=client_ip)


@router.post("/refresh", response_model=TokenOut)
async def refresh(data: RefreshTokenIn, auth: AuthServiceDep) -> object:
    return await auth.refresh(data.refresh_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(current_user: CurrentUserDep, auth: AuthServiceDep) -> None:
    """End the current session: its refresh and access tokens stop working."""
    await auth.logout(current_user)


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_everywhere(current_user: CurrentUserDep, auth: AuthServiceDep) -> None:
    """End every session of the user, on all devices."""
    await auth.logout_everywhere(current_user.id)
