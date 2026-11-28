from payment.core.entities.reservation import Reservation, ReservationStatus, StoredReservation
from payment.core.errors.errors import AlreadyPaid, ReservationExpired, ReservationNotActive
from payment.core.interfaces.clock import Clock
from payment.core.interfaces.reservation_repository import ReservationRepository
from payment.core.use_cases.cas import compare_and_set
from payment.core.use_cases.side_effects import SideEffects
from payment.core.use_cases.transitions import OwnedReservations, SeatEffects


class StartPayment:
    def __init__(self, reservations: ReservationRepository, seat_effects: SeatEffects, side_effects: SideEffects, clock: Clock, extension_seconds: int):
        self._reservations = reservations
        self._owned = OwnedReservations(reservations)
        self._seat_effects = seat_effects
        self._side_effects = side_effects
        self._clock = clock
        self._extension_ms = extension_seconds * 1000

    async def execute(self, reservation_id: str, user_id: str) -> Reservation:
        stored = await self._owned.load(reservation_id, user_id)
        while True:
            reservation = stored.reservation
            now = self._clock.now_ms()
            if reservation.status is ReservationStatus.SOLD:
                raise AlreadyPaid(reservation_id)
            if reservation.status.is_terminal:
                raise ReservationNotActive(reservation_id, reservation.status.value)
            if reservation.is_due(now):
                await self._expire(stored, now)
                raise ReservationExpired(reservation_id)
            if reservation.status is ReservationStatus.PAYING:
                return reservation
            paying = reservation.transition(ReservationStatus.PAYING, now, expires_at=reservation.expires_at + self._extension_ms)
            won = await compare_and_set(self._reservations, stored, paying, self._seat_effects.writer)
            if won is not None:
                self._side_effects.payment_started(won.reservation)
                return won.reservation
            stored = await self._owned.reload(reservation_id)

    async def _expire(self, stored: StoredReservation, now: int) -> None:
        expired = stored.reservation.transition(ReservationStatus.EXPIRED, now)
        won = await compare_and_set(self._reservations, stored, expired, self._seat_effects.writer)
        if won is None:
            return
        released = await self._seat_effects.release(won.reservation)
        await self._seat_effects.settle(won)
        self._side_effects.expired(won.reservation, released)
