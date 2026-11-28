from collections.abc import Coroutine

from app.settings import Settings
from di.container import Ports, build_use_cases
from reservation.core.entities.events import PersistenceEvent, SseEvent
from reservation.core.entities.reservation import Reservation, ReservationStatus, StoredReservation
from reservation.core.entities.seat import AVAILABLE_VALUE, SOLD_VALUE, Seat
from reservation.core.entities.showtime import Showtime, ShowtimeStatus
from reservation.core.interfaces.clock import Clock
from reservation.core.interfaces.event_publisher import EventPublisher
from reservation.core.interfaces.id_generator import IdGenerator
from reservation.core.interfaces.persistence_outbox import PersistenceOutbox
from reservation.core.interfaces.reservation_repository import ReservationRepository
from reservation.core.interfaces.seat_repository import SeatRepository
from reservation.core.interfaces.showtime_repository import ShowtimeRepository
from reservation.core.interfaces.task_runner import TaskRunner

START_MS = 1_764_230_400_000


class FakeClock(Clock):
    def __init__(self, now_ms: int = START_MS):
        self.current_ms = now_ms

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


class FakeShowtimes(ShowtimeRepository):
    def __init__(self):
        self.entries: dict[str, Showtime] = {}

    def add(self, showtime_id: str = "show-1", rows: int = 5, cols: int = 5, price: int = 1000, status: ShowtimeStatus = ShowtimeStatus.OPEN) -> Showtime:
        showtime = Showtime(showtime_id, "Dune", "Hall 1", rows, cols, price, status)
        self.entries[showtime_id] = showtime
        return showtime

    async def get(self, showtime_id: str) -> Showtime | None:
        return self.entries.get(showtime_id)


class FakeSeats(SeatRepository):
    def __init__(self):
        self.values: dict[tuple[str, Seat], str] = {}
        self.stale_view: dict[tuple[str, Seat], str] = {}
        self.log: list[tuple[str, Seat, str]] = []
        self.fail_on_acquire: Seat | None = None
        self.lose_response_on_acquire: Seat | None = None
        self.fail_on_release: Seat | None = None
        self.report_false_after_applying_acquire: Seat | None = None
        self.cas_calls: list[tuple[str, Seat, str, str]] = []
        self.before_cas = None

    def fill(self, showtime: Showtime) -> None:
        for seat in showtime.all_seats():
            self.values[(showtime.id, seat)] = AVAILABLE_VALUE

    def value(self, showtime_id: str, row: int, col: int) -> str | None:
        return self.values.get((showtime_id, Seat(row, col)))

    async def read_view(self, showtime: Showtime) -> dict[Seat, str | None]:
        return {seat: self.stale_view.get((showtime.id, seat), self.values.get((showtime.id, seat))) for seat in showtime.all_seats()}

    async def _cas(self, operation: str, showtime_id: str, seat: Seat, expected: str, new: str) -> bool:
        if self.before_cas is not None:
            await self.before_cas(operation, seat)
        self.log.append((operation, seat, new))
        self.cas_calls.append((operation, seat, expected, new))
        key = (showtime_id, seat)
        if self.values.get(key) != expected:
            return False
        self.values[key] = new
        return True

    async def acquire(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool:
        if self.fail_on_acquire == seat:
            raise ConnectionError("member unreachable")
        result = await self._cas("acquire", showtime_id, seat, AVAILABLE_VALUE, reservation_id)
        if self.lose_response_on_acquire == seat:
            raise ConnectionError("member died after applying the operation")
        if self.report_false_after_applying_acquire == seat:
            return False
        return result

    async def owns(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool:
        return await self._cas("owns", showtime_id, seat, reservation_id, reservation_id)

    async def release(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool:
        if self.fail_on_release == seat:
            raise ConnectionError("member unreachable during release")
        return await self._cas("release", showtime_id, seat, reservation_id, AVAILABLE_VALUE)

    async def sell(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool:
        return await self._cas("sell", showtime_id, seat, reservation_id, SOLD_VALUE)


class FakeReservations(ReservationRepository):
    def __init__(self, log: list | None = None):
        self.entries: dict[str, StoredReservation] = {}
        self.log = log if log is not None else []
        self.before_replace = None
        self.report_lost_after_applying = 0

    def current(self, reservation_id: str) -> Reservation | None:
        stored = self.entries.get(reservation_id)
        return None if stored is None else stored.reservation

    def put(self, reservation: Reservation) -> StoredReservation:
        stored = StoredReservation(reservation, object())
        self.entries[reservation.id] = stored
        return stored

    async def get(self, reservation_id: str) -> StoredReservation | None:
        return self.entries.get(reservation_id)

    async def create(self, reservation: Reservation) -> StoredReservation:
        self.log.append(("create", reservation.id))
        return self.put(reservation)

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

    async def remove(self, current: StoredReservation) -> bool:
        self.log.append(("remove", current.reservation.id))
        stored = self.entries.get(current.reservation.id)
        if stored is None or stored.token is not current.token:
            return False
        del self.entries[current.reservation.id]
        return True

    async def find_due(self, now_ms: int) -> list[StoredReservation]:
        return [s for s in self.entries.values() if s.reservation.status.is_active and s.reservation.expires_at <= now_ms]

    async def find_unsettled(self, updated_before_ms: int) -> list[StoredReservation]:
        return [s for s in self.entries.values() if not s.reservation.settled and s.reservation.status.is_terminal and s.reservation.updated_at <= updated_before_ms]

    async def find_retained(self, updated_before_ms: int) -> list[StoredReservation]:
        return [s for s in self.entries.values() if s.reservation.settled and s.reservation.status.is_terminal and s.reservation.updated_at <= updated_before_ms]


class FakeOutbox(PersistenceOutbox):
    def __init__(self):
        self.events: list[PersistenceEvent] = []
        self.failures_left = 0

    async def add(self, event: PersistenceEvent) -> None:
        if self.failures_left:
            self.failures_left -= 1
            raise ConnectionError("ringbuffer unavailable")
        self.events.append(event)

    def types(self) -> list[str]:
        return [event.type.value for event in self.events]


class FakePublisher(EventPublisher):
    def __init__(self):
        self.events: list[SseEvent] = []

    async def publish(self, event: SseEvent) -> None:
        self.events.append(event)

    def types(self) -> list[str]:
        return [event.type.value for event in self.events]

    def of_type(self, event_type: str) -> list[SseEvent]:
        return [event for event in self.events if event.type.value == event_type]


class FakeRunner(TaskRunner):
    def __init__(self):
        self.queued: list[tuple[str, Coroutine]] = []
        self.kinds: list[tuple[str, object]] = []

    def spawn(self, work: Coroutine, name: str, kind=None) -> None:
        self.kinds.append((name.split()[0], kind))
        self.queued.append((name, work))

    async def run_all(self) -> list[Exception]:
        errors = []
        while self.queued:
            _, work = self.queued.pop(0)
            try:
                await work
            except Exception as error:
                errors.append(error)
        return errors

    def close(self) -> None:
        for _, work in self.queued:
            work.close()


class World:
    def __init__(self, **settings_overrides):
        self.clock = FakeClock()
        self.ids = FakeIds()
        self.showtimes = FakeShowtimes()
        self.seats = FakeSeats()
        self.log: list = []
        self.reservations = FakeReservations(self.log)
        self.outbox = FakeOutbox()
        self.publisher = FakePublisher()
        self.runner = FakeRunner()
        values = {"hold_seconds": 300, "max_seats_per_reservation": 6, "settle_grace_ms": 5000, "reservation_retention_seconds": 3600, "near_cache_enabled": True}
        values.update(settings_overrides)
        self.settings = Settings(**values)
        self.container = build_use_cases(
            Ports(self.showtimes, self.seats, self.reservations, self.outbox, self.publisher, self.runner, self.clock, self.ids, FakeNonces(), "actor-a"),
            self.settings,
        )
        original_acquire = self.seats._cas

        async def logged(operation, showtime_id, seat, expected, new):
            self.log.append((operation, seat))
            return await original_acquire(operation, showtime_id, seat, expected, new)

        self.seats._cas = logged

    def open_showtime(self, **kwargs) -> Showtime:
        showtime = self.showtimes.add(**kwargs)
        self.seats.fill(showtime)
        return showtime

    async def reserve(self, seats: list[tuple[int, int]], user: str = "alice", showtime_id: str = "show-1") -> Reservation:
        return await self.container.reserve_seats.execute(showtime_id, user, [Seat(r, c) for r, c in seats])

    def held_by(self, reservation: Reservation) -> dict:
        return {seat: self.seats.values[(reservation.showtime_id, seat)] for seat in reservation.seats}

    def status(self, reservation_id: str) -> ReservationStatus:
        return self.reservations.current(reservation_id).status
