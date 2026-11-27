from hazelcast.internal.asyncio_proxy.map import Map

from reservation.core.entities.showtime import Showtime
from reservation.core.interfaces.showtime_repository import ShowtimeRepository
from reservation.infrastructure.hazelcast.codec import decode_showtime


class HazelcastShowtimeRepository(ShowtimeRepository):
    def __init__(self, showtimes: Map):
        self._showtimes = showtimes

    async def get(self, showtime_id: str) -> Showtime | None:
        value = await self._showtimes.get(showtime_id)
        return None if value is None else decode_showtime(value.loads())
