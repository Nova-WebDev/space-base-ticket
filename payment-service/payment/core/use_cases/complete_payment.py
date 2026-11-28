from payment.core.entities.reservation import PAID, REFUNDED, Payment, Reservation, ReservationStatus, StoredReservation
from payment.core.errors.errors import AlreadyPaid, InvalidPaymentRequest, PaymentTooLate
from payment.core.interfaces.clock import Clock
from payment.core.interfaces.reservation_repository import ReservationRepository
from payment.core.use_cases.cas import compare_and_set
from payment.core.use_cases.side_effects import SideEffects
from payment.core.use_cases.transitions import OwnedReservations, SeatEffects

NOT_ACTIVE_REASON = "reservation was not active when payment arrived"
EXPIRED_REASON = "hold expired before payment completed"
ALREADY_PAID_REASON = "reservation was already paid with another payment"
MAX_REF_LENGTH = 200


class CompletePayment:
    def __init__(self, reservations: ReservationRepository, seat_effects: SeatEffects, side_effects: SideEffects, clock: Clock):
        self._reservations = reservations
        self._owned = OwnedReservations(reservations)
        self._seat_effects = seat_effects
        self._side_effects = side_effects
        self._clock = clock

    async def execute(self, reservation_id: str, user_id: str, payment_ref: str) -> Reservation:
        if not payment_ref.strip() or len(payment_ref) > MAX_REF_LENGTH:
            raise InvalidPaymentRequest(f"payment_ref must be a non-empty string of at most {MAX_REF_LENGTH} characters", {"field": "payment_ref"})
        stored = await self._owned.load(reservation_id, user_id)
        while True:
            reservation = stored.reservation
            now = self._clock.now_ms()

            recorded = reservation.payment_for(payment_ref)
            if recorded is not None:
                return self._replay(reservation, recorded)

            if reservation.status.is_active:
                outcome = await self._sell(stored, payment_ref, now) if not reservation.is_due(now) else await self._expire_with_refund(stored, payment_ref, now)
            else:
                reason = ALREADY_PAID_REASON if reservation.status is ReservationStatus.SOLD else NOT_ACTIVE_REASON
                outcome = await self._record_refund(stored, payment_ref, reason, now)
            if outcome is not None:
                return outcome
            stored = await self._owned.reload(reservation_id)

    def _replay(self, reservation: Reservation, recorded: Payment) -> Reservation:
        if recorded.is_paid:
            return reservation
        if recorded.reason == ALREADY_PAID_REASON:
            raise AlreadyPaid(reservation.id, recorded.ref, reservation.amount, recorded.reason)
        raise PaymentTooLate(reservation.id, recorded.ref, reservation.amount, recorded.reason)

    async def _sell(self, stored: StoredReservation, payment_ref: str, now: int) -> Reservation | None:
        payment = Payment(payment_ref, PAID, None, now)
        sold = stored.reservation.transition(ReservationStatus.SOLD, now, payments=stored.reservation.payments + (payment,))
        won = await compare_and_set(self._reservations, stored, sold, self._seat_effects.writer)
        if won is None:
            return None
        sold_seats = await self._seat_effects.sell(won.reservation)
        await self._seat_effects.settle(won)
        self._side_effects.paid(won.reservation, payment, sold_seats)
        return won.reservation

    async def _expire_with_refund(self, stored: StoredReservation, payment_ref: str, now: int) -> None:
        payment = Payment(payment_ref, REFUNDED, EXPIRED_REASON, now)
        late = stored.reservation.transition(ReservationStatus.EXPIRED, now, payments=stored.reservation.payments + (payment,))
        won = await compare_and_set(self._reservations, stored, late, self._seat_effects.writer)
        if won is None:
            return None
        released = await self._seat_effects.release(won.reservation)
        await self._seat_effects.settle(won)
        self._side_effects.payment_failed(won.reservation, payment, released)
        raise PaymentTooLate(late.id, payment_ref, late.amount, EXPIRED_REASON)

    async def _record_refund(self, stored: StoredReservation, payment_ref: str, reason: str, now: int) -> None:
        payment = Payment(payment_ref, REFUNDED, reason, now)
        refunded = stored.reservation.with_payment(payment, now)
        won = await compare_and_set(self._reservations, stored, refunded, self._seat_effects.writer)
        if won is None:
            return None
        self._side_effects.payment_failed(won.reservation, payment, [])
        self._replay(won.reservation, payment)
