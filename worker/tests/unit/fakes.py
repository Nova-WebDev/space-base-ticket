import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime

from app.kernel.clock import Clock
from app.kernel.ids import IdGenerator
from showtime.core.entities.showtime import Showtime, ShowtimeEntry, ShowtimeStatus, SpaceStatus, StoredShowtimeEntry
from showtime.core.interfaces.showtime_repository import ShowtimeRepository
from showtime.core.interfaces.showtime_space import ShowtimeSpace


class SimulatedCrash(Exception):
    pass


class FakeClock(Clock):
    def __init__(self, now_ms: int = 1_764_230_400_000):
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
        return f"00000000-0000-7000-8000-{self.counter:012d}"


class Crashes:
    def __init__(self):
        self.pending: set[str] = set()

    def arm(self, step: str) -> None:
        self.pending.add(step)

    def check(self, step: str) -> None:
        if step in self.pending:
            self.pending.discard(step)
            raise SimulatedCrash(step)


class InMemoryShowtimeRepository(ShowtimeRepository):
    def __init__(self, crashes: Crashes | None = None):
        self.rows: dict[str, Showtime] = {}
        self.crashes = crashes or Crashes()
        self.lock_available = True

    async def add(self, showtime: Showtime) -> None:
        self.rows[showtime.id] = showtime

    async def get(self, showtime_id: str) -> Showtime | None:
        return self.rows.get(showtime_id)

    async def reschedule(self, showtime_id: str, sale_opens_at: datetime, now: datetime) -> Showtime | None:
        current = self.rows.get(showtime_id)
        if current is None or current.status is not ShowtimeStatus.SCHEDULED:
            return None
        self.rows[showtime_id] = replace(current, sale_opens_at=sale_opens_at, updated_at=now)
        return self.rows[showtime_id]

    async def find_due(self, now: datetime) -> list[Showtime]:
        pending = (ShowtimeStatus.SCHEDULED, ShowtimeStatus.LOADING)
        return sorted((s for s in self.rows.values() if s.status in pending and s.sale_opens_at <= now), key=lambda s: s.sale_opens_at)

    async def claim_loading(self, showtime_id: str, now: datetime) -> bool:
        self.crashes.check("claim_loading")
        current = self.rows.get(showtime_id)
        if current is None or current.status is ShowtimeStatus.OPEN or current.sale_opens_at > now:
            return False
        self.rows[showtime_id] = replace(current, status=ShowtimeStatus.LOADING, updated_at=now)
        return True

    async def mark_open(self, showtime_id: str, now: datetime) -> None:
        self.crashes.check("mark_open")
        current = self.rows[showtime_id]
        if current.status is not ShowtimeStatus.OPEN:
            self.rows[showtime_id] = replace(current, status=ShowtimeStatus.OPEN, updated_at=now)

    @asynccontextmanager
    async def loader_lock(self) -> AsyncIterator[bool]:
        yield self.lock_available


class InMemoryShowtimeSpace(ShowtimeSpace):
    def __init__(self, crashes: Crashes | None = None):
        self.showtimes: dict[str, str] = {}
        self.seats: dict[str, str] = {}
        self.crashes = crashes or Crashes()
        self.fill_calls = 0

    async def get(self, showtime_id: str) -> StoredShowtimeEntry | None:
        raw = self.showtimes.get(showtime_id)
        if raw is None:
            return None
        data = json.loads(raw)
        entry = ShowtimeEntry(**{**data, "status": SpaceStatus(data["status"])})
        return StoredShowtimeEntry(entry, raw)

    async def put_loading(self, entry: ShowtimeEntry) -> None:
        self.crashes.check("put_loading")
        self.showtimes[entry.id] = _encode(entry)

    async def fill_seats(self, showtime_id: str, rows: int, cols: int) -> None:
        self.fill_calls += 1
        keys = [f"{showtime_id}:{row}-{col}" for row in range(1, rows + 1) for col in range(1, cols + 1)]
        half = len(keys) // 2
        for key in keys[:half]:
            self.seats[key] = "A"
        self.crashes.check("fill_seats")
        for key in keys[half:]:
            self.seats[key] = "A"

    async def open(self, loading: StoredShowtimeEntry, opened: ShowtimeEntry) -> bool:
        self.crashes.check("open")
        if self.showtimes.get(opened.id) != loading.token:
            return False
        self.showtimes[opened.id] = _encode(opened)
        return True


def _encode(entry: ShowtimeEntry) -> str:
    return json.dumps({**entry.__dict__, "status": entry.status.value}, separators=(",", ":"))
