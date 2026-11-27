import logging

from reservation.core.entities.reservation import ReservationStatus
from reservation.core.interfaces.clock import Clock
from reservation.core.interfaces.reservation_repository import ReservationRepository
from reservation.core.use_cases.side_effects import SideEffects
from reservation.core.use_cases.transitions import Transitions

log = logging.getLogger("ticket-service")


class RepairUnsettledReservations:
    def __init__(self, reservations: ReservationRepository, transitions: Transitions, side_effects: SideEffects, clock: Clock, settle_grace_ms: int):
        self._reservations = reservations
        self._transitions = transitions
        self._side_effects = side_effects
        self._clock = clock
        self._settle_grace_ms = settle_grace_ms

    async def execute(self) -> int:
        repaired = 0
        for stored in await self._reservations.find_unsettled(self._clock.now_ms() - self._settle_grace_ms):
            reservation = stored.reservation
            if reservation.settled or reservation.status.is_active:
                continue
            try:
                if reservation.status is ReservationStatus.SOLD:
                    changed = await self._transitions.sell_seats(stored)
                else:
                    changed = await self._transitions.release_seats(stored)
                settled = await self._transitions.settle(stored)
            except Exception:
                log.exception(f"[repair] repairing {reservation.id} failed; it will be retried")
                continue
            if settled is not None and settled.reservation.settled:
                repaired += 1
                self._side_effects.reservation_repaired(reservation, changed)
        return repaired
