from reservation.core.interfaces.clock import Clock
from reservation.core.interfaces.reservation_repository import ReservationRepository


class PurgeRetainedReservations:
    def __init__(self, reservations: ReservationRepository, clock: Clock, retention_seconds: int):
        self._reservations = reservations
        self._clock = clock
        self._retention_ms = retention_seconds * 1000

    async def execute(self) -> int:
        removed = 0
        for stored in await self._reservations.find_retained(self._clock.now_ms() - self._retention_ms):
            reservation = stored.reservation
            if reservation.settled and reservation.status.is_terminal and await self._reservations.remove(stored):
                removed += 1
        return removed
