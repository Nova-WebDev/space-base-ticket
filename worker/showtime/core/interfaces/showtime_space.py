from abc import ABC, abstractmethod

from showtime.core.entities.showtime import ShowtimeEntry, StoredShowtimeEntry


class ShowtimeSpace(ABC):
    @abstractmethod
    async def get(self, showtime_id: str) -> StoredShowtimeEntry | None: ...

    @abstractmethod
    async def put_loading(self, entry: ShowtimeEntry) -> None: ...

    @abstractmethod
    async def fill_seats(self, showtime_id: str, rows: int, cols: int) -> None: ...

    @abstractmethod
    async def open(self, loading: StoredShowtimeEntry, opened: ShowtimeEntry) -> bool: ...
