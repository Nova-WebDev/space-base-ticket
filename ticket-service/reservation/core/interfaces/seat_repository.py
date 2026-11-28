from abc import ABC, abstractmethod

from reservation.core.entities.seat import Seat
from reservation.core.entities.showtime import Showtime


class SeatRepository(ABC):
    @abstractmethod
    async def read_view(self, showtime: Showtime) -> dict[Seat, str | None]: ...

    @abstractmethod
    async def acquire(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool: ...

    @abstractmethod
    async def owns(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool: ...

    @abstractmethod
    async def release(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool: ...

    @abstractmethod
    async def sell(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool: ...
