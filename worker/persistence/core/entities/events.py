import json
from dataclasses import dataclass
from enum import StrEnum

from app.kernel.errors import DomainError

TERMINAL_SOLD = "sold"


class EventType(StrEnum):
    CREATED = "reservation.created"
    PAYMENT_STARTED = "reservation.payment_started"
    SOLD = "reservation.sold"
    EXPIRED = "reservation.expired"
    CANCELLED = "reservation.cancelled"


class MalformedEvent(DomainError):
    code = "MALFORMED_EVENT"


@dataclass(frozen=True)
class PaymentSnapshot:
    ref: str
    result: str
    reason: str | None
    recorded_at: int


@dataclass(frozen=True)
class ReservationSnapshot:
    id: str
    showtime_id: str
    user_id: str
    seats: tuple[tuple[int, int], ...]
    amount: int
    status: str
    expires_at: int
    payments: tuple[PaymentSnapshot, ...]
    version: int
    created_at: int
    updated_at: int

    @property
    def is_sold(self) -> bool:
        return self.status == TERMINAL_SOLD


@dataclass(frozen=True)
class PersistenceEvent:
    sequence: int
    event_id: str
    type: EventType
    reservation: ReservationSnapshot
    occurred_at: int


@dataclass(frozen=True)
class UnreadableItem:
    sequence: int
    raw: str
    error: str


@dataclass(frozen=True)
class ReadBatch:
    items: list[tuple[int, str]]

    @property
    def first_sequence(self) -> int:
        return self.items[0][0]

    @property
    def last_sequence(self) -> int:
        return self.items[-1][0]


@dataclass(frozen=True)
class ApplyReport:
    applied: int
    double_sales: list[dict]
    violations: int


def parse_item(sequence: int, raw: str) -> PersistenceEvent:
    try:
        data = json.loads(raw)
        snapshot = data["reservation"]
        return PersistenceEvent(
            sequence=sequence,
            event_id=str(data["event_id"]),
            type=EventType(data["type"]),
            occurred_at=int(data["occurred_at"]),
            reservation=ReservationSnapshot(
                id=str(snapshot["id"]),
                showtime_id=str(snapshot["showtime_id"]),
                user_id=str(snapshot["user_id"]),
                seats=tuple((int(row), int(col)) for row, col in snapshot["seats"]),
                amount=int(snapshot["amount"]),
                status=str(snapshot["status"]),
                expires_at=int(snapshot["expires_at"]),
                payments=tuple(PaymentSnapshot(str(payment["ref"]), str(payment["result"]), payment.get("reason"), int(payment["recorded_at"])) for payment in snapshot["payments"]),
                version=int(snapshot["version"]),
                created_at=int(snapshot["created_at"]),
                updated_at=int(snapshot["updated_at"]),
            ),
        )
    except (ValueError, KeyError, TypeError) as error:
        raise MalformedEvent(f"item {sequence} is not a persistence event: {error!r}") from error
