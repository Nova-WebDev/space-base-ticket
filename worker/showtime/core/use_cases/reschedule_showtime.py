from datetime import datetime

from app.kernel.clock import Clock
from app.kernel.ids import is_uuid
from showtime.core.entities.showtime import Showtime, require_aware
from showtime.core.errors.errors import ShowtimeAlreadyLoading, ShowtimeNotFound
from showtime.core.interfaces.showtime_repository import ShowtimeRepository


class RescheduleShowtime:
    def __init__(self, repository: ShowtimeRepository, clock: Clock):
        self._repository = repository
        self._clock = clock

    async def execute(self, showtime_id: str, sale_opens_at: datetime) -> Showtime:
        require_aware("sale_opens_at", sale_opens_at)
        if not is_uuid(showtime_id):
            raise ShowtimeNotFound(showtime_id)
        updated = await self._repository.reschedule(showtime_id, sale_opens_at, self._clock.now())
        if updated is not None:
            return updated
        current = await self._repository.get(showtime_id)
        if current is None:
            raise ShowtimeNotFound(showtime_id)
        raise ShowtimeAlreadyLoading(showtime_id, current.status.value)
