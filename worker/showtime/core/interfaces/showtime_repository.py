from abc import ABC, abstractmethod
from contextlib import AbstractAsyncContextManager
from datetime import datetime

from showtime.core.entities.showtime import Showtime


class ShowtimeRepository(ABC):
    @abstractmethod
    async def add(self, showtime: Showtime) -> None: ...

    @abstractmethod
    async def get(self, showtime_id: str) -> Showtime | None: ...

    @abstractmethod
    async def reschedule(self, showtime_id: str, sale_opens_at: datetime, now: datetime) -> Showtime | None: ...

    @abstractmethod
    async def find_due(self, now: datetime) -> list[Showtime]: ...

    @abstractmethod
    async def claim_loading(self, showtime_id: str, now: datetime) -> bool: ...

    @abstractmethod
    async def mark_open(self, showtime_id: str, now: datetime) -> None: ...

    @abstractmethod
    def loader_lock(self) -> AbstractAsyncContextManager[bool]: ...
