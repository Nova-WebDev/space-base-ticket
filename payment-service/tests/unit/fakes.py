from collections.abc import Coroutine
from dataclasses import replace

from app.settings import Settings
from di.container import Ports, build_use_cases
from payment.core.entities.events import PersistenceEvent, SseEvent
from payment.core.entities.reservation import Reservation, ReservationStatus, StoredReservation
from payment.core.entities.seat import AVAILABLE_VALUE, SOLD_VALUE, Seat
from payment.core.interfaces.clock import Clock
from payment.core.interfaces.event_publisher import EventPublisher
from payment.core.interfaces.id_generator import IdGenerator
from payment.core.interfaces.persistence_outbox import PersistenceOutbox
from payment.core.interfaces.reservation_repository import ReservationRepository
from payment.core.interfaces.seat_repository import SeatRepository
from payment.core.interfaces.task_runner import TaskRunner

START_MS = 1_764_230_400_000
HOLD_MS = 300_000
EXTENSION_S = 180


class FakeClock(Clock):
    def __init__(self):
        self.current_ms = START_MS

    def now_ms(self) -> int:
        return self.current_ms

    def advance(self, milliseconds: int) -> None:
        self.current_ms += milliseconds


class FakeIds(IdGenerator):
    def __init__(self):
        self.counter = 0

    def new_id(self) -> str:
        self.counter += 1
        return f"id-{self.counter:04d}"


class FakeNonces(IdGenerator):
    def __init__(self):
        self.counter = 0

    def new_id(self) -> str:
        self.counter += 1
        return f"n-{self.counter:05d}"


class FakeReservations(ReservationRepository):
    def __init__(self):
        self.entries: dict[str, StoredReservation] = {}
        self.before_replace = None
        self.report_lost_after_applying = 0

    def current(self, reservation_id: str) -> Reservation:
        return self.entries[reservation_id].reservation

    def put(self, reservation: Reservation) -> StoredReservation:
        stored = StoredReservation(reservation, object())
        self.entries[reservation.id] = stored
        return stored

    async def get(self, reservation_id: str) -> StoredReservation | None:
        return self.entries.get(reservation_id)

    async def replace(self, current: StoredReservation, new: Reservation) -> StoredReservation | None:
        if self.before_replace is not None:
            hook, self.before_replace = self.before_replace, None
            await hook(current, new)
        stored = self.entries.get(new.id)
        if stored is None or stored.token is not current.token:
            return None
        written = self.put(new)
        if self.report_lost_after_applying:
            self.report_lost_after_applying -= 1
            return None
        return written

    async def find_written(self, written: Reservation) -> StoredReservation | None:
        stored = self.entries.get(written.id)
        return stored if stored is not None and stored.reservation == written else None


class FakeSeats(SeatRepository):
    def __init__(self):
        self.values: dict[tuple[str, Seat], str] = {}
        self.before_cas = None

    async def _cas(self, showtime_id, seat, expected, new) -> bool:
        if self.before_cas is not None:
            hook, self.before_cas = self.before_cas, None
            await hook()
        if self.values.get((showtime_id, seat)) != expected:
            return False
        self.values[(showtime_id, seat)] = new
        return True

    async def release(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool:
        return await self._cas(showtime_id, seat, reservation_id, AVAILABLE_VALUE)

    async def sell(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool:
        return await self._cas(showtime_id, seat, reservation_id, SOLD_VALUE)


class FakeOutbox(PersistenceOutbox):
    def __init__(self):
        self.events: list[PersistenceEvent] = []

    async def add(self, event: PersistenceEvent) -> None:
        self.events.append(event)

    def types(self) -> list[str]:
        return [event.type.value for event in self.events]


class FakePublisher(EventPublisher):
    def __init__(self):
        self.events: list[SseEvent] = []

    async def publish(self, event: SseEvent) -> None:
        self.events.append(event)

    def types(self) -> list[str]:
        return sorted(event.type.value for event in self.events)

    def of_type(self, event_type: str) -> list[SseEvent]:
        return [event for event in self.events if event.type.value == event_type]


class FakeRunner(TaskRunner):
    def __init__(self):
        self.queued: list[Coroutine] = []

    def spawn(self, work: Coroutine, name: str, kind=None) -> None:
        self.queued.append(work)

    async def run_all(self) -> None:
        while self.queued:
            await self.queued.pop(0)

    def close(self) -> None:
        for work in self.queued:
            work.close()


class World:
    def __init__(self):
        self.clock = FakeClock()
        self.ids = FakeIds()
        self.reservations = FakeReservations()
        self.seats = FakeSeats()
        self.outbox = FakeOutbox()
        self.publisher = FakePublisher()
        self.runner = FakeRunner()
        self.container = build_use_cases(
            Ports(self.reservations, self.seats, self.outbox, self.publisher, self.runner, self.clock, self.ids, FakeNonces(), "actor-p"),
            Settings(payment_extension_seconds=EXTENSION_S),
        )

    def place(self, status: ReservationStatus = ReservationStatus.HELD, seats=((1, 1), (1, 2)), user: str = "alice", expires_in: int = HOLD_MS, **changes) -> Reservation:
        now = self.clock.now_ms()
        reservation = Reservation(
            id="r-1", showtime_id="show-1", user_id=user, seats=tuple(Seat(r, c) for r, c in seats), amount=1000 * len(seats),
            status=status, expires_at=now + expires_in, settled=False, payments=(), version=1, created_at=now, updated_at=now,
        )
        reservation = replace(reservation, **changes)
        self.reservations.put(reservation)
        seat_value = {ReservationStatus.SOLD: SOLD_VALUE}.get(status, reservation.id if status.is_active else AVAILABLE_VALUE)
        for seat in reservation.seats:
            self.seats.values[("show-1", seat)] = seat_value
        return reservation

    def seat_values(self) -> set[str]:
        return {value for (showtime, _), value in self.seats.values.items() if showtime == "show-1"}

    async def start(self, user: str = "alice") -> Reservation:
        return await self.container.start_payment.execute("r-1", user)

    async def complete(self, ref: str = "pay-1", user: str = "alice") -> Reservation:
        return await self.container.complete_payment.execute("r-1", user, ref)
