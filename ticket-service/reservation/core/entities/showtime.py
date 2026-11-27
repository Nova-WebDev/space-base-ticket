from dataclasses import dataclass
from enum import StrEnum

from reservation.core.entities.seat import Seat


class ShowtimeStatus(StrEnum):
    LOADING = "loading"
    OPEN = "open"


@dataclass(frozen=True)
class Showtime:
    id: str
    title: str
    hall: str
    rows: int
    cols: int
    price: int
    status: ShowtimeStatus

    @property
    def is_open(self) -> bool:
        return self.status is ShowtimeStatus.OPEN

    def contains(self, seat: Seat) -> bool:
        return 1 <= seat.row <= self.rows and 1 <= seat.col <= self.cols

    def all_seats(self) -> list[Seat]:
        return [Seat(row, col) for row in range(1, self.rows + 1) for col in range(1, self.cols + 1)]
