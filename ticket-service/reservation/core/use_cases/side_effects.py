from reservation.core.entities.events import BROADCAST, PersistenceEvent, PersistenceEventType, SseEvent, SseEventType
from reservation.core.entities.reservation import Reservation, ReservationStatus
from reservation.core.entities.seat import Seat
from reservation.core.interfaces.clock import Clock
from reservation.core.interfaces.event_publisher import EventPublisher
from reservation.core.interfaces.id_generator import IdGenerator
from reservation.core.interfaces.persistence_outbox import PersistenceOutbox
from reservation.core.interfaces.task_runner import TaskKind, TaskRunner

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

    def reservation_created(self, reservation: Reservation) -> None:
        self._runner.spawn(self._publish(self._broadcast(reservation, SseEventType.SEATS_HELD, {"seats": seat_list(reservation.seats)})), f"sse seats.held {reservation.id}", TaskKind.SSE)
        self._runner.spawn(self._persist_then_confirm(reservation), f"persist created {reservation.id}", TaskKind.PERSISTENCE)

    def reservation_cancelled(self, reservation: Reservation, released: list[Seat]) -> None:
        self._runner.spawn(self._persist(reservation), f"persist cancelled {reservation.id}", TaskKind.PERSISTENCE)
        if released:
            self._runner.spawn(self._publish(self._released(reservation, released, "cancelled")), f"sse seats.released {reservation.id}", TaskKind.SSE)

    def reservation_expired(self, reservation: Reservation, released: list[Seat]) -> None:
        self._runner.spawn(self._persist(reservation), f"persist expired {reservation.id}", TaskKind.PERSISTENCE)
        if released:
            self._runner.spawn(self._publish(self._released(reservation, released, "expired")), f"sse seats.released {reservation.id}", TaskKind.SSE)
        self._runner.spawn(self._publish(self._to_owner(reservation, SseEventType.RESERVATION_EXPIRED, {"reservation_id": reservation.id})), f"sse reservation.expired {reservation.id}", TaskKind.SSE)

    def reservation_repaired(self, reservation: Reservation, changed: list[Seat]) -> None:
        self._runner.spawn(self._persist(reservation), f"persist repaired {reservation.id}", TaskKind.PERSISTENCE)
        if not changed:
            return
        if reservation.status is ReservationStatus.SOLD:
            event = self._broadcast(reservation, SseEventType.SEATS_SOLD, {"seats": seat_list(changed)})
        else:
            event = self._released(reservation, changed, reservation.status.value)
        self._runner.spawn(self._publish(event), f"sse repair {reservation.id}", TaskKind.SSE)

    async def _persist_then_confirm(self, reservation: Reservation) -> None:
        await self._persist(reservation)
        await self._publish(self._to_owner(reservation, SseEventType.RESERVATION_CONFIRMED, {
            "reservation_id": reservation.id,
            "showtime_id": reservation.showtime_id,
            "seats": seat_list(reservation.seats),
            "amount": reservation.amount,
            "expires_at": self._iso(reservation.expires_at),
        }))

    async def _persist(self, reservation: Reservation) -> None:
        await self._outbox.add(PersistenceEvent(self._ids.new_id(), PERSISTENCE_TYPE_BY_STATUS[reservation.status], reservation, self._clock.now_ms()))

    async def _publish(self, event: SseEvent) -> None:
        await self._publisher.publish(event)

    def _released(self, reservation: Reservation, seats: list[Seat], reason: str) -> SseEvent:
        return self._broadcast(reservation, SseEventType.SEATS_RELEASED, {"seats": seat_list(seats), "reason": reason})

    def _broadcast(self, reservation: Reservation, event_type: SseEventType, data: dict) -> SseEvent:
        return self._event(reservation, event_type, BROADCAST, {"showtime_id": reservation.showtime_id, **data})

    def _to_owner(self, reservation: Reservation, event_type: SseEventType, data: dict) -> SseEvent:
        return self._event(reservation, event_type, reservation.user_id, data)

    def _event(self, reservation: Reservation, event_type: SseEventType, target: str, data: dict) -> SseEvent:
        return SseEvent(self._ids.new_id(), event_type, target, reservation.showtime_id, reservation.version, self._clock.now_ms(), data)
