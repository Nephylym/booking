from fastapi import APIRouter, status

from app.presentation.api.dependencies import BookingServiceDep, CurrentUserDep, PaginationDep
from app.presentation.api.schemas import (
    BookingCancelOut,
    BookingIn,
    BookingOut,
    BookingQuoteOut,
    PageOut,
)

router = APIRouter(prefix="/bookings", tags=["Bookings"])


@router.get("/my", response_model=PageOut[BookingOut])
async def list_my_bookings(
    current_user: CurrentUserDep, page: PaginationDep, bookings: BookingServiceDep
) -> object:
    return await bookings.list_for_user(current_user.id, page)


@router.post("/quote", response_model=BookingQuoteOut)
async def quote_booking(data: BookingIn, bookings: BookingServiceDep) -> object:
    """Calculate the price of a stay without booking it."""
    return await bookings.quote(data.to_dto())


@router.post("", response_model=BookingOut, status_code=status.HTTP_201_CREATED)
async def create_booking(
    data: BookingIn, current_user: CurrentUserDep, bookings: BookingServiceDep
) -> object:
    return await bookings.create(current_user.id, data.to_dto())


@router.delete("/{booking_id}", response_model=BookingCancelOut)
async def cancel_booking(
    booking_id: int, current_user: CurrentUserDep, bookings: BookingServiceDep
) -> BookingCancelOut:
    booking = await bookings.cancel(current_user.id, booking_id)
    return BookingCancelOut(booking_id=booking_id, refunded_points=booking.total_price)
