from __future__ import annotations

from app.application.dto import RegisterUser, UpdateUser
from app.application.ports import PasswordHasher, SessionStore, UsersUnitOfWork
from app.domain.entities import User
from app.domain.exceptions import AlreadyExistsError, AuthenticationError, NotFoundError


class UserService:
    """User accounts: sign-up, profile and password."""

    def __init__(
        self, uow: UsersUnitOfWork, hasher: PasswordHasher, sessions: SessionStore
    ) -> None:
        self._uow = uow
        self._hasher = hasher
        self._sessions = sessions

    async def register(self, data: RegisterUser) -> User:
        email = data.email.lower()
        async with self._uow as uow:
            if await uow.users.get_by_email(email):
                raise AlreadyExistsError("User with this email already exists")
            user = await uow.users.add(
                User(
                    name=data.name,
                    surname=data.surname,
                    patronymic=data.patronymic,
                    email=email,
                    hashed_password=await self._hasher.hash(data.password),
                )
            )
            await uow.commit()
        return user

    async def get(self, user_id: int) -> User:
        async with self._uow as uow:
            user = await uow.users.get(user_id)
        if user is None:
            raise NotFoundError("User not found")
        return user

    async def update_profile(self, user_id: int, data: UpdateUser) -> User:
        async with self._uow as uow:
            user = await self._get_for_update(uow, user_id)
            updated = user.with_profile(**data.changes())

            if updated.email != user.email and await uow.users.get_by_email(updated.email):
                raise AlreadyExistsError("User with this email already exists")

            updated = await uow.users.update(updated)
            await uow.commit()
        return updated

    async def change_password(self, user_id: int, current_password: str, new_password: str) -> None:
        """Change the password and sign the user out everywhere."""
        async with self._uow as uow:
            user = await self._get_for_update(uow, user_id)
            if not await self._hasher.verify(current_password, user.hashed_password):
                raise AuthenticationError("Incorrect password")
            await uow.users.update(user.with_password_hash(await self._hasher.hash(new_password)))
            await uow.commit()
        # Whoever knew the old password must not keep a live session.
        await self._sessions.revoke_all(user_id)

    @staticmethod
    async def _get_for_update(uow: UsersUnitOfWork, user_id: int) -> User:
        user = await uow.users.get(user_id, for_update=True)
        if user is None:
            raise NotFoundError("User not found")
        return user
