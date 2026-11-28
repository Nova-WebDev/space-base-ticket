from dataclasses import dataclass, replace
from enum import StrEnum

from reservation.core.entities.seat import Seat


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

    @classmethod
    def hold(cls, reservation_id: str, showtime_id: str, user_id: str, seats: list[Seat], price: int, now_ms: int, hold_ms: int) -> "Reservation":
        ordered = tuple(sorted(seats))
        return cls(
            id=reservation_id,
            showtime_id=showtime_id,
            user_id=user_id,
            seats=ordered,
            amount=price * len(ordered),
            status=ReservationStatus.HELD,
            expires_at=now_ms + hold_ms,
            settled=False,
            payments=(),
            version=1,
            created_at=now_ms,
            updated_at=now_ms,
        )

    def is_due(self, now_ms: int) -> bool:
        return now_ms >= self.expires_at

    def is_owned_by(self, user_id: str) -> bool:
        return self.user_id == user_id

    def transition(self, status: ReservationStatus, now_ms: int, **changes) -> "Reservation":
        return replace(self, status=status, version=self.version + 1, updated_at=now_ms, settled=False, **changes)

    def settle(self) -> "Reservation":
        return replace(self, settled=True)


@dataclass(frozen=True)
class StoredReservation:
    reservation: Reservation
    token: object
