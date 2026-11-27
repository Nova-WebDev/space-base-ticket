from payment.core.entities.reservation import PAID, REFUNDED, Payment, Reservation, ReservationStatus
from payment.core.errors.errors import AlreadyPaid, InvalidPaymentRequest, PaymentNotStarted, PaymentTooLate
from payment.core.interfaces.clock import Clock
from payment.core.interfaces.reservation_repository import ReservationRepository
from payment.core.use_cases.side_effects import SideEffects
from payment.core.use_cases.transitions import OwnedReservations, SeatEffects

NOT_ACTIVE_REASON = "reservation was not active when payment arrived"
EXPIRED_REASON = "hold expired before payment completed"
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
            status = reservation.status

            if status is ReservationStatus.HELD:
                if reservation.is_due(now):
                    await self._expire_held(stored, now)
                raise PaymentNotStarted(reservation_id, ReservationStatus.EXPIRED.value if reservation.is_due(now) else status.value)

            if status is ReservationStatus.SOLD:
                if reservation.payment is not None and reservation.payment.ref == payment_ref:
                    return reservation
                raise AlreadyPaid(reservation_id)

            if status.is_terminal:
                if reservation.refunded:
                    raise PaymentTooLate(reservation_id, reservation.payment.ref, reservation.amount, reservation.payment.reason)
                refunded = reservation.with_payment(Payment(payment_ref, REFUNDED, NOT_ACTIVE_REASON), now)
                if await self._reservations.replace(stored, refunded) is not None:
                    self._side_effects.payment_failed(refunded, [])
                    raise PaymentTooLate(reservation_id, payment_ref, refunded.amount, NOT_ACTIVE_REASON)
                stored = await self._owned.reload(reservation_id)
                continue

            if not reservation.is_due(now):
                sold = reservation.transition(ReservationStatus.SOLD, now, payment=Payment(payment_ref, PAID, None))
                won = await self._reservations.replace(stored, sold)
                if won is not None:
                    sold_seats = await self._seat_effects.sell(sold)
                    await self._seat_effects.settle(won)
                    self._side_effects.paid(sold, sold_seats)
                    return sold
            else:
                late = reservation.transition(ReservationStatus.EXPIRED, now, payment=Payment(payment_ref, REFUNDED, EXPIRED_REASON))
                won = await self._reservations.replace(stored, late)
                if won is not None:
                    released = await self._seat_effects.release(late)
                    await self._seat_effects.settle(won)
                    self._side_effects.payment_failed(late, released)
                    raise PaymentTooLate(reservation_id, payment_ref, late.amount, EXPIRED_REASON)
            stored = await self._owned.reload(reservation_id)

    async def _expire_held(self, stored, now: int) -> None:
        expired = stored.reservation.transition(ReservationStatus.EXPIRED, now)
        won = await self._reservations.replace(stored, expired)
        if won is None:
            return
        released = await self._seat_effects.release(expired)
        await self._seat_effects.settle(won)
        self._side_effects.expired(expired, released)
