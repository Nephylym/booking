from typing import Annotated

from fastapi import APIRouter, Query, status

from app.presentation.api.dependencies import CurrentUserDep, HotelServiceDep
from app.presentation.api.schemas import (
    HotelCreateIn,
    HotelFiltersIn,
    HotelOut,
    HotelUpdateIn,
    RoomOut,
)

router = APIRouter(prefix="/hotels", tags=["Hotels"])


@router.get("", response_model=list[HotelOut])
async def list_hotels(
    filters: Annotated[HotelFiltersIn, Query()], hotels: HotelServiceDep
) -> object:
    return await hotels.search(filters.to_dto())


@router.get("/my", response_model=list[HotelOut])
async def list_my_hotels(current_user: CurrentUserDep, hotels: HotelServiceDep) -> object:
    return await hotels.list_owned(current_user.id)


@router.get("/{hotel_id}", response_model=HotelOut)
async def get_hotel(hotel_id: int, hotels: HotelServiceDep) -> object:
    return await hotels.get(hotel_id)


@router.get("/{hotel_id}/rooms", response_model=list[RoomOut])
async def list_hotel_rooms(hotel_id: int, hotels: HotelServiceDep) -> object:
    return await hotels.list_rooms(hotel_id)


@router.post("", response_model=HotelOut, status_code=status.HTTP_201_CREATED)
async def create_hotel(
    data: HotelCreateIn, current_user: CurrentUserDep, hotels: HotelServiceDep
) -> object:
    return await hotels.create(current_user.id, data.to_dto())


@router.patch("/{hotel_id}", response_model=HotelOut)
async def update_hotel(
    hotel_id: int,
    data: HotelUpdateIn,
    current_user: CurrentUserDep,
    hotels: HotelServiceDep,
) -> object:
    return await hotels.update(current_user.id, hotel_id, data.to_dto())


@router.delete("/{hotel_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_hotel(
    hotel_id: int, current_user: CurrentUserDep, hotels: HotelServiceDep
) -> None:
    await hotels.delete(current_user.id, hotel_id)
