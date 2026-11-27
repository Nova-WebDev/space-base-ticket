from reservation.core.entities.reservation import Reservation, StoredReservation
from reservation.core.errors.errors import ReservationNotFound
from reservation.core.interfaces.clock import Clock
from reservation.core.interfaces.reservation_repository import ReservationRepository
from reservation.core.use_cases.transitions import Transitions


class OwnedReservations:
    def __init__(self, reservations: ReservationRepository):
        self._reservations = reservations

    async def load(self, reservation_id: str, user_id: str) -> StoredReservation:
        stored = await self._reservations.get(reservation_id)
        if stored is None or not stored.reservation.is_owned_by(user_id):
            raise ReservationNotFound(reservation_id)
        return stored


class GetReservation:
    def __init__(self, reservations: ReservationRepository, transitions: Transitions, clock: Clock):
        self._owned = OwnedReservations(reservations)
        self._transitions = transitions
        self._clock = clock

    async def execute(self, reservation_id: str, user_id: str) -> Reservation:
        stored = await self._owned.load(reservation_id, user_id)
        while stored.reservation.status.is_active and stored.reservation.is_due(self._clock.now_ms()):
            current = (await self._transitions.expire(stored)).current
            if current is None:
                raise ReservationNotFound(reservation_id)
            stored = current
        return stored.reservation
