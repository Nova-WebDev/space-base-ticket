from dataclasses import dataclass

from reservation.core.entities.seat import SeatState, SeatView
from reservation.core.entities.showtime import Showtime
from reservation.core.errors.errors import SaleNotOpen, ShowtimeNotFound
from reservation.core.interfaces.seat_repository import SeatRepository
from reservation.core.interfaces.showtime_repository import ShowtimeRepository


@dataclass(frozen=True)
class SeatMap:
    showtime: Showtime
    seats: list[SeatView]


class GetSeatMap:
    def __init__(self, showtimes: ShowtimeRepository, seats: SeatRepository):
        self._showtimes = showtimes
        self._seats = seats

    async def execute(self, showtime_id: str) -> SeatMap:
        showtime = await self._showtimes.get(showtime_id)
        if showtime is None:
            raise ShowtimeNotFound(showtime_id)
        if not showtime.is_open:
            raise SaleNotOpen(showtime_id)
        values = await self._seats.read_view(showtime)
        return SeatMap(showtime, [SeatView(seat, SeatState.of(values.get(seat))) for seat in showtime.all_seats()])
