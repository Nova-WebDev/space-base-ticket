from hazelcast.internal.asyncio_proxy.map import Map

from payment.core.entities.reservation import Reservation, StoredReservation
from payment.core.interfaces.reservation_repository import ReservationRepository
from payment.infrastructure.hazelcast.codec import decode_reservation, encode_reservation


class HazelcastReservationRepository(ReservationRepository):
    def __init__(self, reservations: Map):
        self._reservations = reservations

    async def get(self, reservation_id: str) -> StoredReservation | None:
        value = await self._reservations.get(reservation_id)
        return None if value is None else StoredReservation(decode_reservation(value.loads()), value)

    async def replace(self, current: StoredReservation, new: Reservation) -> StoredReservation | None:
        value = encode_reservation(new)
        if await self._reservations.replace_if_same(new.id, current.token, value):
            return StoredReservation(new, value)
        return None

    async def find_written(self, written: Reservation) -> StoredReservation | None:
        value = await self._reservations.get(written.id)
        if value is not None and value.to_string() == encode_reservation(written).to_string():
            return StoredReservation(written, value)
        return None
