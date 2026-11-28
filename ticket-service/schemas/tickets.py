from pydantic import BaseModel, ConfigDict, Field, StrictInt

from app.kernel.timefmt import ms_to_iso
from reservation.core.entities.reservation import Reservation
from reservation.core.entities.seat import Seat
from reservation.core.use_cases.get_seat_map import SeatMap


class SeatPosition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row: StrictInt
    col: StrictInt


class ReserveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seats: list[SeatPosition] = Field(max_length=1000)

    def to_seats(self) -> list[Seat]:
        return [Seat(position.row, position.col) for position in self.seats]


class SeatStateResponse(BaseModel):
    row: int
    col: int
    state: str


class SeatMapResponse(BaseModel):
    showtime_id: str
    title: str
    hall: str
    rows: int
    cols: int
    price: int
    seats: list[SeatStateResponse]

    @classmethod
    def of(cls, seat_map: SeatMap) -> "SeatMapResponse":
        showtime = seat_map.showtime
        return cls(
            showtime_id=showtime.id,
            title=showtime.title,
            hall=showtime.hall,
            rows=showtime.rows,
            cols=showtime.cols,
            price=showtime.price,
            seats=[SeatStateResponse(row=view.seat.row, col=view.seat.col, state=view.state.value) for view in seat_map.seats],
        )


class ReservePendingResponse(BaseModel):
    reservation_id: str
    status: str
    seats: list[SeatPosition]
    amount: int
    expires_at: str

    @classmethod
    def of(cls, reservation: Reservation) -> "ReservePendingResponse":
        return cls(
            reservation_id=reservation.id,
            status="pending",
            seats=[SeatPosition(row=seat.row, col=seat.col) for seat in reservation.seats],
            amount=reservation.amount,
            expires_at=ms_to_iso(reservation.expires_at),
        )


class PaymentResponse(BaseModel):
    ref: str
    result: str
    reason: str | None
    recorded_at: str


class ReservationResponse(BaseModel):
    reservation_id: str
    showtime_id: str
    seats: list[SeatPosition]
    amount: int
    status: str
    expires_at: str
    payments: list[PaymentResponse]

    @classmethod
    def of(cls, reservation: Reservation) -> "ReservationResponse":
        return cls(
            reservation_id=reservation.id,
            showtime_id=reservation.showtime_id,
            seats=[SeatPosition(row=seat.row, col=seat.col) for seat in reservation.seats],
            amount=reservation.amount,
            status=reservation.status.value,
            expires_at=ms_to_iso(reservation.expires_at),
            payments=[PaymentResponse(ref=payment.ref, result=payment.result, reason=payment.reason, recorded_at=ms_to_iso(payment.recorded_at)) for payment in reservation.payments],
        )


class CancelResponse(BaseModel):
    reservation_id: str
    status: str
