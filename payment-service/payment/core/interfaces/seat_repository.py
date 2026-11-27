from abc import ABC, abstractmethod

from payment.core.entities.seat import Seat


class SeatRepository(ABC):
    @abstractmethod
    async def release(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool: ...

    @abstractmethod
    async def sell(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool: ...
