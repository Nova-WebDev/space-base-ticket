from app.kernel.clock import Clock
from app.kernel.ids import IdGenerator
from showtime.core.entities.showtime import Showtime, ShowtimeDraft
from showtime.core.interfaces.showtime_repository import ShowtimeRepository


class CreateShowtime:
    def __init__(self, repository: ShowtimeRepository, clock: Clock, ids: IdGenerator):
        self._repository = repository
        self._clock = clock
        self._ids = ids

    async def execute(self, draft: ShowtimeDraft) -> Showtime:
        draft.validate()
        showtime = Showtime.schedule(self._ids.new_id(), draft, self._clock.now())
        await self._repository.add(showtime)
        return showtime
