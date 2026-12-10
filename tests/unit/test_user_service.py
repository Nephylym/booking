import pytest

from app.application.dto import UpdateUser
from app.application.services.login import LoginService
from app.application.services.sessions import SessionService
from app.application.services.users import UserService
from app.domain.entities import User
from app.domain.exceptions import AlreadyExistsError, AuthenticationError, NotFoundError
from tests.fakes import FakeDatabase


async def test_get_missing_user(user_service: UserService) -> None:
    with pytest.raises(NotFoundError):
        await user_service.get(999)


async def test_update_profile_changes_only_given_fields(
    user_service: UserService, user: User
) -> None:
    updated = await user_service.update_profile(user.id, UpdateUser(name="Mykyta"))

    assert updated.name == "Mykyta"
    assert updated.surname == user.surname
    assert updated.email == user.email


async def test_update_profile_rejects_taken_email(
    user_service: UserService, user: User, other_user: User
) -> None:
    with pytest.raises(AlreadyExistsError):
        await user_service.update_profile(
            user.id,
            UpdateUser(email="OTHER@example.com"),
        )


async def test_change_password(user_service: UserService, user: User, db: FakeDatabase) -> None:
    await user_service.change_password(user.id, "password1", "newpassword")
    assert db.users.rows[user.id].hashed_password == "hashed:newpassword"


async def test_change_password_requires_current_password(
    user_service: UserService, user: User, db: FakeDatabase
) -> None:
    with pytest.raises(AuthenticationError):
        await user_service.change_password(user.id, "wrong", "newpassword")
    assert db.users.rows[user.id].hashed_password == "hashed:password1"


async def test_change_password_signs_out_everywhere(
    user_service: UserService,
    login_service: LoginService,
    session_service: SessionService,
    user: User,
) -> None:
    pair = await login_service.login("owner@example.com", "password1")

    await user_service.change_password(user.id, "password1", "newpassword")

    with pytest.raises(AuthenticationError):
        await session_service.authenticate(pair.access_token)
    with pytest.raises(AuthenticationError):
        await session_service.refresh(pair.refresh_token)


async def test_update_profile_does_not_touch_other_fields(
    user_service: UserService, user: User, db: FakeDatabase
) -> None:
    await user_service.update_profile(user.id, UpdateUser(surname="New"))
    stored = db.users.rows[user.id]
    assert (stored.surname, stored.points, stored.hashed_password) == (
        "New",
        user.points,
        user.hashed_password,
    )
