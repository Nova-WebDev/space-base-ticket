import asyncio

from hazelcast.internal.asyncio_proxy.map import Map

from reservation.core.entities.seat import AVAILABLE_VALUE, SOLD_VALUE, Seat
from reservation.core.entities.showtime import Showtime
from reservation.core.interfaces.seat_repository import SeatRepository
from reservation.infrastructure.hazelcast.keys import seat_key


class HazelcastSeatRepository(SeatRepository):
    def __init__(self, seats: Map, near_cache_enabled: bool):
        self._seats = seats
        self._near_cache_enabled = near_cache_enabled
        self._in_flight: dict[str, asyncio.Task] = {}

    async def read_view(self, showtime: Showtime) -> dict[Seat, str | None]:
        if not self._near_cache_enabled:
            seats = showtime.all_seats()
            keys = [seat_key(showtime.id, seat) for seat in seats]
            found = await self._seats.get_all(keys)
            return dict(zip(seats, (found.get(key) for key in keys)))
        shared = self._in_flight.get(showtime.id)
        if shared is None:
            shared = asyncio.create_task(self._read_near_cached(showtime), name=f"seat-map {showtime.id}")
            self._in_flight[showtime.id] = shared
            shared.add_done_callback(lambda _: self._in_flight.pop(showtime.id, None))
        return await asyncio.shield(shared)

    async def _read_near_cached(self, showtime: Showtime) -> dict[Seat, str | None]:
        seats = showtime.all_seats()
        values = await asyncio.gather(*(self._seats.get(seat_key(showtime.id, seat)) for seat in seats))
        return dict(zip(seats, values))

    async def acquire(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool:
        return await self._seats.replace_if_same(seat_key(showtime_id, seat), AVAILABLE_VALUE, reservation_id)

    async def owns(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool:
        return await self._seats.replace_if_same(seat_key(showtime_id, seat), reservation_id, reservation_id)

    async def release(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool:
        return await self._seats.replace_if_same(seat_key(showtime_id, seat), reservation_id, AVAILABLE_VALUE)

    async def sell(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool:
        return await self._seats.replace_if_same(seat_key(showtime_id, seat), reservation_id, SOLD_VALUE)
