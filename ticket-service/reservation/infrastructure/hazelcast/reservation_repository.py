from hazelcast.internal.asyncio_proxy.map import Map
from hazelcast.predicate import and_, equal, in_, less_or_equal

from reservation.core.entities.reservation import Reservation, ReservationStatus, StoredReservation
from reservation.core.interfaces.reservation_repository import ReservationRepository
from reservation.infrastructure.hazelcast.codec import decode_reservation, encode_reservation

ACTIVE = (ReservationStatus.HELD.value, ReservationStatus.PAYING.value)
TERMINAL = (ReservationStatus.SOLD.value, ReservationStatus.EXPIRED.value, ReservationStatus.CANCELLED.value)


class HazelcastReservationRepository(ReservationRepository):
    def __init__(self, reservations: Map):
        self._reservations = reservations

    async def get(self, reservation_id: str) -> StoredReservation | None:
        value = await self._reservations.get(reservation_id)
        return None if value is None else StoredReservation(decode_reservation(value.loads()), value)

    async def create(self, reservation: Reservation) -> StoredReservation:
        value = encode_reservation(reservation)
        await self._reservations.set(reservation.id, value)
        return StoredReservation(reservation, value)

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

    async def remove(self, current: StoredReservation) -> bool:
        return await self._reservations.remove_if_same(current.reservation.id, current.token)

    async def find_due(self, now_ms: int) -> list[StoredReservation]:
        return await self._query(and_(in_("status", *ACTIVE), less_or_equal("expires_at", now_ms)))

    async def find_unsettled(self, updated_before_ms: int) -> list[StoredReservation]:
        return await self._query(and_(equal("settled", False), in_("status", *TERMINAL), less_or_equal("updated_at", updated_before_ms)))

    async def find_retained(self, updated_before_ms: int) -> list[StoredReservation]:
        return await self._query(and_(equal("settled", True), in_("status", *TERMINAL), less_or_equal("updated_at", updated_before_ms)))

    async def _query(self, predicate) -> list[StoredReservation]:
        return [StoredReservation(decode_reservation(value.loads()), value) for _, value in await self._reservations.entry_set(predicate)]
