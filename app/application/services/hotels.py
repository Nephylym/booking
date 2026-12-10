from __future__ import annotations

from app.application.dto import CreateHotel, UpdateHotel
from app.application.ports import CatalogInvalidator, CatalogUnitOfWork
from app.domain.entities import Hotel
from app.domain.exceptions import AlreadyExistsError, NotFoundError, PermissionDeniedError


async def get_owned_hotel(uow: CatalogUnitOfWork, hotel_id: int, owner_id: int) -> Hotel:
    hotel = await uow.hotels.get(hotel_id)
    if hotel is None:
        raise NotFoundError("Hotel not found")
    if not hotel.is_owned_by(owner_id):
        raise PermissionDeniedError("You are not the owner of this hotel")
    return hotel


class HotelService:
    """Changes to hotels. Reading goes through HotelCatalog."""

    def __init__(self, uow: CatalogUnitOfWork, invalidator: CatalogInvalidator) -> None:
        self._uow = uow
        self._invalidator = invalidator

    async def create(self, owner_id: int, data: CreateHotel) -> Hotel:
        async with self._uow as uow:
            if await uow.hotels.get_by_name(data.name):
                raise AlreadyExistsError("Hotel with this name already exists")
            hotel = await uow.hotels.add(
                Hotel(
                    name=data.name,
                    country=data.country,
                    city=data.city,
                    address=data.address,
                    grade=data.grade,
                    restaurant=data.restaurant,
                    gym=data.gym,
                    owner_id=owner_id,
                )
            )
            await uow.commit()

        await self._invalidator.hotel_added()
        return hotel

    async def update(self, owner_id: int, hotel_id: int, data: UpdateHotel) -> Hotel:
        async with self._uow as uow:
            hotel = await get_owned_hotel(uow, hotel_id, owner_id)
            updated = hotel.with_details(**data.changes())

            if updated.name != hotel.name and await uow.hotels.get_by_name(updated.name):
                raise AlreadyExistsError("Hotel with this name already exists")

            updated = await uow.hotels.update(updated)
            await uow.commit()

        await self._invalidator.hotel_changed(hotel_id)
        return updated

    async def delete(self, owner_id: int, hotel_id: int) -> None:
        """Soft delete: the hotel and its rooms disappear from the catalog."""
        async with self._uow as uow:
            hotel = await get_owned_hotel(uow, hotel_id, owner_id)
            await uow.hotels.update(hotel.deactivate())
            await uow.rooms.deactivate_by_hotel(hotel_id)
            await uow.commit()

        await self._invalidator.hotel_changed(hotel_id)
