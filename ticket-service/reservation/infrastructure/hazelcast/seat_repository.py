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

    async def read_view(self, showtime: Showtime) -> dict[Seat, str | None]:
        seats = showtime.all_seats()
        keys = [seat_key(showtime.id, seat) for seat in seats]
        if self._near_cache_enabled:
            values = await asyncio.gather(*(self._seats.get(key) for key in keys))
        else:
            found = await self._seats.get_all(keys)
            values = [found.get(key) for key in keys]
        return dict(zip(seats, values))

    async def acquire(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool:
        return await self._seats.replace_if_same(seat_key(showtime_id, seat), AVAILABLE_VALUE, reservation_id)

    async def release(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool:
        return await self._seats.replace_if_same(seat_key(showtime_id, seat), reservation_id, AVAILABLE_VALUE)

    async def sell(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool:
        return await self._seats.replace_if_same(seat_key(showtime_id, seat), reservation_id, SOLD_VALUE)
