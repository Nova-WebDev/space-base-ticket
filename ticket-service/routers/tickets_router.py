from fastapi import APIRouter, Depends

from app.validation import route_with_validation_error
from di.container import Container
from di.dependencies import current_user_id, get_container
from reservation.core.errors.errors import InvalidSeats
from schemas.tickets import CancelResponse, ReservationResponse, ReservePendingResponse, ReserveRequest, SeatMapResponse

router = APIRouter(prefix="/api/tickets", route_class=route_with_validation_error(InvalidSeats, "seats are invalid"))


@router.get("/showtimes/{showtime_id}/seats", response_model=SeatMapResponse)
async def seat_map(showtime_id: str, container: Container = Depends(get_container)) -> SeatMapResponse:
    return SeatMapResponse.of(await container.get_seat_map.execute(showtime_id))


@router.post("/showtimes/{showtime_id}/reservations", status_code=202, response_model=ReservePendingResponse)
async def reserve(showtime_id: str, body: ReserveRequest, user_id: str = Depends(current_user_id), container: Container = Depends(get_container)) -> ReservePendingResponse:
    return ReservePendingResponse.of(await container.reserve_seats.execute(showtime_id, user_id, body.to_seats()))


@router.get("/reservations/{reservation_id}", response_model=ReservationResponse)
async def get_reservation(reservation_id: str, user_id: str = Depends(current_user_id), container: Container = Depends(get_container)) -> ReservationResponse:
    return ReservationResponse.of(await container.get_reservation.execute(reservation_id, user_id))


@router.delete("/reservations/{reservation_id}", response_model=CancelResponse)
async def cancel_reservation(reservation_id: str, user_id: str = Depends(current_user_id), container: Container = Depends(get_container)) -> CancelResponse:
    cancelled = await container.cancel_reservation.execute(reservation_id, user_id)
    return CancelResponse(reservation_id=cancelled.id, status=cancelled.status.value)
