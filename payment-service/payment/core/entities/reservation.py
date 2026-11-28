from dataclasses import dataclass, replace
from enum import StrEnum

from payment.core.entities.seat import Seat

PAID = "paid"
REFUNDED = "refunded"


class ReservationStatus(StrEnum):
    HELD = "held"
    PAYING = "paying"
    SOLD = "sold"
    EXPIRED = "expired"
    CANCELLED = "cancelled"

    @property
    def is_active(self) -> bool:
        return self in (ReservationStatus.HELD, ReservationStatus.PAYING)

    @property
    def is_terminal(self) -> bool:
        return not self.is_active


@dataclass(frozen=True)
class Payment:
    ref: str
    result: str
    reason: str | None
    recorded_at: int

    @property
    def is_paid(self) -> bool:
        return self.result == PAID


@dataclass(frozen=True)
class Reservation:
    id: str
    showtime_id: str
    user_id: str
    seats: tuple[Seat, ...]
    amount: int
    status: ReservationStatus
    expires_at: int
    settled: bool
    payments: tuple[Payment, ...]
    version: int
    created_at: int
    updated_at: int
    actor: str = ""
    nonce: str = ""

    def is_due(self, now_ms: int) -> bool:
        return now_ms >= self.expires_at

    def is_owned_by(self, user_id: str) -> bool:
        return self.user_id == user_id

    def transition(self, status: ReservationStatus, now_ms: int, **changes) -> "Reservation":
        return replace(self, status=status, version=self.version + 1, updated_at=now_ms, settled=False, **changes)

    def settle(self) -> "Reservation":
        return replace(self, settled=True)

    def with_payment(self, payment: Payment, now_ms: int) -> "Reservation":
        return replace(self, payments=self.payments + (payment,), version=self.version + 1, updated_at=now_ms)

    def payment_for(self, ref: str) -> Payment | None:
        return next((payment for payment in self.payments if payment.ref == ref), None)

    @property
    def paid_payment(self) -> Payment | None:
        return next((payment for payment in self.payments if payment.is_paid), None)


@dataclass(frozen=True)
class StoredReservation:
    reservation: Reservation
    token: object
