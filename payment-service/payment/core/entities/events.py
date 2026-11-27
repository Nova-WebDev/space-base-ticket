from dataclasses import dataclass, field
from enum import StrEnum

from payment.core.entities.reservation import Reservation

BROADCAST = "*"


class SseEventType(StrEnum):
    SEATS_RELEASED = "seats.released"
    SEATS_SOLD = "seats.sold"
    RESERVATION_PAYMENT_STARTED = "reservation.payment_started"
    RESERVATION_PAID = "reservation.paid"
    RESERVATION_EXPIRED = "reservation.expired"
    RESERVATION_PAYMENT_FAILED = "reservation.payment_failed"


class PersistenceEventType(StrEnum):
    CREATED = "reservation.created"
    PAYMENT_STARTED = "reservation.payment_started"
    SOLD = "reservation.sold"
    EXPIRED = "reservation.expired"
    CANCELLED = "reservation.cancelled"


@dataclass(frozen=True)
class SseEvent:
    event_id: str
    type: SseEventType
    target: str
    showtime_id: str
    version: int
    occurred_at: int
    data: dict = field(default_factory=dict)


@dataclass(frozen=True)
class PersistenceEvent:
    event_id: str
    type: PersistenceEventType
    reservation: Reservation
    occurred_at: int
