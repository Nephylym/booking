from fastapi import APIRouter, status

from app.presentation.api.dependencies import CurrentUserDep, UserServiceDep
from app.presentation.api.schemas import PasswordChangeIn, UserOut, UserUpdateIn

router = APIRouter(prefix="/users", tags=["Users"])


@router.get("/me", response_model=UserOut)
async def get_me(current_user: CurrentUserDep, users: UserServiceDep) -> object:
    return await users.get(current_user.id)


@router.patch("/me", response_model=UserOut)
async def update_me(
    data: UserUpdateIn, current_user: CurrentUserDep, users: UserServiceDep
) -> object:
    return await users.update_profile(current_user.id, data.to_dto())


@router.put("/me/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    data: PasswordChangeIn, current_user: CurrentUserDep, users: UserServiceDep
) -> None:
    await users.change_password(current_user.id, data.current_password, data.new_password)
