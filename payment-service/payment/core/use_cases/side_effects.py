from payment.core.entities.events import BROADCAST, PersistenceEvent, PersistenceEventType, SseEvent, SseEventType
from payment.core.entities.reservation import Payment, Reservation, ReservationStatus
from payment.core.entities.seat import Seat
from payment.core.interfaces.clock import Clock
from payment.core.interfaces.event_publisher import EventPublisher
from payment.core.interfaces.id_generator import IdGenerator
from payment.core.interfaces.persistence_outbox import PersistenceOutbox
from payment.core.interfaces.task_runner import TaskKind, TaskRunner

PERSISTENCE_TYPE_BY_STATUS = {
    ReservationStatus.HELD: PersistenceEventType.CREATED,
    ReservationStatus.PAYING: PersistenceEventType.PAYMENT_STARTED,
    ReservationStatus.SOLD: PersistenceEventType.SOLD,
    ReservationStatus.EXPIRED: PersistenceEventType.EXPIRED,
    ReservationStatus.CANCELLED: PersistenceEventType.CANCELLED,
}


def seat_list(seats) -> list[dict]:
    return [seat.as_dict() for seat in seats]


class SideEffects:
    def __init__(self, runner: TaskRunner, outbox: PersistenceOutbox, publisher: EventPublisher, ids: IdGenerator, clock: Clock, iso):
        self._runner = runner
        self._outbox = outbox
        self._publisher = publisher
        self._ids = ids
        self._clock = clock
        self._iso = iso

    def payment_started(self, reservation: Reservation) -> None:
        self._persist(reservation)
        self._send(self._to_owner(reservation, SseEventType.RESERVATION_PAYMENT_STARTED, {"reservation_id": reservation.id, "expires_at": self._iso(reservation.expires_at)}))

    def paid(self, reservation: Reservation, payment: Payment, sold: list[Seat]) -> None:
        self._persist(reservation)
        if sold:
            self._send(self._broadcast(reservation, SseEventType.SEATS_SOLD, {"seats": seat_list(sold)}))
        self._send(self._to_owner(reservation, SseEventType.RESERVATION_PAID, {"reservation_id": reservation.id, "payment_ref": payment.ref}))

    def expired(self, reservation: Reservation, released: list[Seat]) -> None:
        self._persist(reservation)
        self._released(reservation, released)
        self._send(self._to_owner(reservation, SseEventType.RESERVATION_EXPIRED, {"reservation_id": reservation.id}))

    def payment_failed(self, reservation: Reservation, payment: Payment, released: list[Seat]) -> None:
        self._persist(reservation)
        self._released(reservation, released)
        self._send(self._to_owner(reservation, SseEventType.RESERVATION_PAYMENT_FAILED, {
            "reservation_id": reservation.id,
            "payment_ref": payment.ref,
            "refund": {"amount": reservation.amount, "reason": payment.reason},
        }))

    def _released(self, reservation: Reservation, released: list[Seat]) -> None:
        if released:
            self._send(self._broadcast(reservation, SseEventType.SEATS_RELEASED, {"seats": seat_list(released), "reason": "expired"}))

    def _persist(self, reservation: Reservation) -> None:
        event = PersistenceEvent(self._ids.new_id(), PERSISTENCE_TYPE_BY_STATUS[reservation.status], reservation, self._clock.now_ms())
        self._runner.spawn(self._outbox.add(event), f"persist {event.type} {reservation.id}", TaskKind.PERSISTENCE)

    def _send(self, event: SseEvent) -> None:
        self._runner.spawn(self._publisher.publish(event), f"sse {event.type} {event.event_id}", TaskKind.SSE)

    def _broadcast(self, reservation: Reservation, event_type: SseEventType, data: dict) -> SseEvent:
        return self._event(reservation, event_type, BROADCAST, {"showtime_id": reservation.showtime_id, **data})

    def _to_owner(self, reservation: Reservation, event_type: SseEventType, data: dict) -> SseEvent:
        return self._event(reservation, event_type, reservation.user_id, data)

    def _event(self, reservation: Reservation, event_type: SseEventType, target: str, data: dict) -> SseEvent:
        return SseEvent(self._ids.new_id(), event_type, target, reservation.showtime_id, reservation.version, self._clock.now_ms(), data)
