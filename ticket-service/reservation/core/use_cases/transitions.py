import logging
from dataclasses import dataclass

from reservation.core.entities.reservation import ReservationStatus, StoredReservation
from reservation.core.entities.seat import Seat
from reservation.core.interfaces.clock import Clock
from reservation.core.interfaces.reservation_repository import ReservationRepository
from reservation.core.interfaces.seat_repository import SeatRepository
from reservation.core.use_cases.cas import Writer, compare_and_set
from reservation.core.use_cases.side_effects import SideEffects

log = logging.getLogger("ticket-service")

SETTLE_ATTEMPTS = 3


@dataclass(frozen=True)
class Outcome:
    current: StoredReservation | None
    won: bool


class Transitions:
    def __init__(self, reservations: ReservationRepository, seats: SeatRepository, side_effects: SideEffects, clock: Clock, writer: Writer):
        self._reservations = reservations
        self._writer = writer
        self._seats = seats
        self._side_effects = side_effects
        self._clock = clock

    async def expire(self, current: StoredReservation) -> Outcome:
        expired = current.reservation.transition(ReservationStatus.EXPIRED, self._clock.now_ms())
        won = await compare_and_set(self._reservations, current, expired, self._writer)
        if won is None:
            return Outcome(await self._reservations.get(current.reservation.id), False)
        released = await self.release_seats(won)
        settled = await self.settle(won)
        self._side_effects.reservation_expired(won.reservation, released)
        return Outcome(settled or won, True)

    async def cancel(self, current: StoredReservation) -> StoredReservation | None:
        cancelled = current.reservation.transition(ReservationStatus.CANCELLED, self._clock.now_ms())
        won = await compare_and_set(self._reservations, current, cancelled, self._writer)
        if won is None:
            return None
        released = await self.release_seats(won)
        settled = await self.settle(won)
        self._side_effects.reservation_cancelled(won.reservation, released)
        return settled or won

    async def release_seats(self, stored: StoredReservation) -> list[Seat]:
        reservation = stored.reservation
        return [seat for seat in reservation.seats if await self._seats.release(reservation.showtime_id, seat, reservation.id)]

    async def sell_seats(self, stored: StoredReservation) -> list[Seat]:
        reservation = stored.reservation
        return [seat for seat in reservation.seats if await self._seats.sell(reservation.showtime_id, seat, reservation.id)]

    async def settle(self, stored: StoredReservation) -> StoredReservation | None:
        current = stored
        for _ in range(SETTLE_ATTEMPTS):
            if current is None or current.reservation.settled or current.reservation.status.is_active:
                return current
            settled = await compare_and_set(self._reservations, current, current.reservation.settle(), self._writer)
            if settled is not None:
                return settled
            current = await self._reservations.get(stored.reservation.id)
            if current is not None and current.reservation.status is not stored.reservation.status:
                log.error(f"[settle] reservation {stored.reservation.id} left terminal status {stored.reservation.status}")
                return current
        log.warning(f"[settle] reservation {stored.reservation.id} not settled after {SETTLE_ATTEMPTS} attempts; repair will finish it")
        return current
