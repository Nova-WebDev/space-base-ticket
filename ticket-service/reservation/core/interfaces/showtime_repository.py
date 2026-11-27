from abc import ABC, abstractmethod

from reservation.core.entities.showtime import Showtime


class ShowtimeRepository(ABC):
    @abstractmethod
    async def get(self, showtime_id: str) -> Showtime | None: ...
