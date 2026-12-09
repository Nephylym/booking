from fastapi import APIRouter, status

from app.presentation.api.dependencies import CurrentUserDep, RoomServiceDep
from app.presentation.api.schemas import RoomCreateIn, RoomOut, RoomUpdateIn

router = APIRouter(prefix="/rooms", tags=["Rooms"])


@router.get("/{room_id}", response_model=RoomOut)
async def get_room(room_id: int, rooms: RoomServiceDep) -> object:
    return await rooms.get(room_id)


@router.post("", response_model=RoomOut, status_code=status.HTTP_201_CREATED)
async def create_room(
    data: RoomCreateIn, current_user: CurrentUserDep, rooms: RoomServiceDep
) -> object:
    return await rooms.create(current_user.id, data.to_dto())


@router.patch("/{room_id}", response_model=RoomOut)
async def update_room(
    room_id: int, data: RoomUpdateIn, current_user: CurrentUserDep, rooms: RoomServiceDep
) -> object:
    return await rooms.update(current_user.id, room_id, data.to_dto())


@router.delete("/{room_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_room(room_id: int, current_user: CurrentUserDep, rooms: RoomServiceDep) -> None:
    await rooms.delete(current_user.id, room_id)
