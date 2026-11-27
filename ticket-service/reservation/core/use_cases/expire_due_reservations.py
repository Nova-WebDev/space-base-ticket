import logging

from reservation.core.interfaces.clock import Clock
from reservation.core.interfaces.reservation_repository import ReservationRepository
from reservation.core.use_cases.transitions import Transitions

log = logging.getLogger("ticket-service")


class ExpireDueReservations:
    def __init__(self, reservations: ReservationRepository, transitions: Transitions, clock: Clock):
        self._reservations = reservations
        self._transitions = transitions
        self._clock = clock

    async def execute(self) -> int:
        expired = 0
        for stored in await self._reservations.find_due(self._clock.now_ms()):
            reservation = stored.reservation
            if not (reservation.status.is_active and reservation.is_due(self._clock.now_ms())):
                continue
            try:
                outcome = await self._transitions.expire(stored)
            except Exception:
                log.exception(f"[reaper] expiring {reservation.id} failed; it will be retried")
                continue
            if outcome.won:
                expired += 1
        return expired
