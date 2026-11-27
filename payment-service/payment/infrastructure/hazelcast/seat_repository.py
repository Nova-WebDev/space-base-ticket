from hazelcast.internal.asyncio_proxy.map import Map

from payment.core.entities.seat import AVAILABLE_VALUE, SOLD_VALUE, Seat
from payment.core.interfaces.seat_repository import SeatRepository
from payment.infrastructure.hazelcast.keys import seat_key


class HazelcastSeatRepository(SeatRepository):
    def __init__(self, seats: Map):
        self._seats = seats

    async def release(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool:
        return await self._seats.replace_if_same(seat_key(showtime_id, seat), reservation_id, AVAILABLE_VALUE)

    async def sell(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool:
        return await self._seats.replace_if_same(seat_key(showtime_id, seat), reservation_id, SOLD_VALUE)
