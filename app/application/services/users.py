from __future__ import annotations

from app.application.dto import UpdateUser
from app.application.ports import PasswordHasher, UnitOfWork
from app.domain.entities import User
from app.domain.exceptions import AlreadyExistsError, AuthenticationError, NotFoundError


class UserService:
    def __init__(self, uow: UnitOfWork, hasher: PasswordHasher) -> None:
        self._uow = uow
        self._hasher = hasher

    async def get(self, user_id: int) -> User:
        async with self._uow as uow:
            user = await uow.users.get(user_id)
        if user is None:
            raise NotFoundError("User not found")
        return user

    async def update_profile(self, user_id: int, data: UpdateUser) -> User:
        changes = data.changes()
        if "email" in changes:
            changes["email"] = changes["email"].lower()

        async with self._uow as uow:
            user = await uow.users.get(user_id, for_update=True)
            if user is None:
                raise NotFoundError("User not found")

            new_email: str | None = changes.get("email")
            if new_email and new_email != user.email and await uow.users.get_by_email(new_email):
                raise AlreadyExistsError("User with this email already exists")

            for key, value in changes.items():
                setattr(user, key, value)
            user = await uow.users.update(user)
            await uow.commit()
        return user

    async def change_password(self, user_id: int, current_password: str, new_password: str) -> None:
        async with self._uow as uow:
            user = await uow.users.get(user_id, for_update=True)
            if user is None:
                raise NotFoundError("User not found")
            if not await self._hasher.verify(current_password, user.hashed_password):
                raise AuthenticationError("Incorrect password")
            user.hashed_password = await self._hasher.hash(new_password)
            await uow.users.update(user)
            await uow.commit()
