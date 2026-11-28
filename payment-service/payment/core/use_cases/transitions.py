import logging
from dataclasses import dataclass

from payment.core.entities.reservation import Reservation, StoredReservation
from payment.core.entities.seat import Seat
from payment.core.errors.errors import ReservationNotFound
from payment.core.interfaces.reservation_repository import ReservationRepository
from payment.core.interfaces.seat_repository import SeatRepository
from payment.core.use_cases.cas import Writer, compare_and_set

log = logging.getLogger("payment-service")

SETTLE_ATTEMPTS = 3


@dataclass(frozen=True)
class OwnedReservations:
    reservations: ReservationRepository

    async def load(self, reservation_id: str, user_id: str) -> StoredReservation:
        stored = await self.reservations.get(reservation_id)
        if stored is None or not stored.reservation.is_owned_by(user_id):
            raise ReservationNotFound(reservation_id)
        return stored

    async def reload(self, reservation_id: str) -> StoredReservation:
        stored = await self.reservations.get(reservation_id)
        if stored is None:
            raise ReservationNotFound(reservation_id)
        return stored


class SeatEffects:
    def __init__(self, reservations: ReservationRepository, seats: SeatRepository, writer: Writer):
        self._reservations = reservations
        self._seats = seats
        self.writer = writer

    async def release(self, reservation: Reservation) -> list[Seat]:
        return [seat for seat in reservation.seats if await self._seats.release(reservation.showtime_id, seat, reservation.id)]

    async def sell(self, reservation: Reservation) -> list[Seat]:
        return [seat for seat in reservation.seats if await self._seats.sell(reservation.showtime_id, seat, reservation.id)]

    async def settle(self, stored: StoredReservation) -> StoredReservation | None:
        current = stored
        for _ in range(SETTLE_ATTEMPTS):
            if current is None or current.reservation.settled or current.reservation.status.is_active:
                return current
            settled = await compare_and_set(self._reservations, current, current.reservation.settle(), self.writer)
            if settled is not None:
                return settled
            current = await self._reservations.get(stored.reservation.id)
            if current is not None and current.reservation.status is not stored.reservation.status:
                log.error(f"[settle] reservation {stored.reservation.id} left terminal status {stored.reservation.status}")
                return current
        log.warning(f"[settle] reservation {stored.reservation.id} not settled after {SETTLE_ATTEMPTS} attempts; the ticket-service repair will finish it")
        return current
