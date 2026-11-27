from app.kernel.ids import is_uuid
from showtime.core.entities.showtime import ShowtimeView
from showtime.core.errors.errors import ShowtimeNotFound
from showtime.core.interfaces.showtime_repository import ShowtimeRepository
from showtime.core.interfaces.showtime_space import ShowtimeSpace


class GetShowtime:
    def __init__(self, repository: ShowtimeRepository, space: ShowtimeSpace):
        self._repository = repository
        self._space = space

    async def execute(self, showtime_id: str) -> ShowtimeView:
        if not is_uuid(showtime_id):
            raise ShowtimeNotFound(showtime_id)
        showtime = await self._repository.get(showtime_id)
        if showtime is None:
            raise ShowtimeNotFound(showtime_id)
        stored = await self._space.get(showtime_id)
        return ShowtimeView(showtime, stored.entry.status if stored else None)
