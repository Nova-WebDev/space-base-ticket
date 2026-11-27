from reservation.core.entities.reservation import Reservation, ReservationStatus
from reservation.core.errors.errors import ReservationNotCancellable, ReservationNotFound
from reservation.core.interfaces.clock import Clock
from reservation.core.interfaces.reservation_repository import ReservationRepository
from reservation.core.use_cases.get_reservation import OwnedReservations
from reservation.core.use_cases.transitions import Transitions


class CancelReservation:
    def __init__(self, reservations: ReservationRepository, transitions: Transitions, clock: Clock):
        self._reservations = reservations
        self._owned = OwnedReservations(reservations)
        self._transitions = transitions
        self._clock = clock

    async def execute(self, reservation_id: str, user_id: str) -> Reservation:
        stored = await self._owned.load(reservation_id, user_id)
        while True:
            reservation = stored.reservation
            if reservation.status.is_active and reservation.is_due(self._clock.now_ms()):
                expired = (await self._transitions.expire(stored)).current
                status = expired.reservation.status.value if expired else ReservationStatus.EXPIRED.value
                raise ReservationNotCancellable(reservation_id, status)
            if reservation.status is not ReservationStatus.HELD:
                raise ReservationNotCancellable(reservation_id, reservation.status.value)
            cancelled = await self._transitions.cancel(stored)
            if cancelled is not None:
                return cancelled.reservation
            reloaded = await self._reservations.get(reservation_id)
            if reloaded is None:
                raise ReservationNotFound(reservation_id)
            stored = reloaded
