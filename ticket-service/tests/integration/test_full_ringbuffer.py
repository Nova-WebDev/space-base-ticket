import asyncio
import logging
import time
import uuid

from di.container import build_container
from reservation.core.entities.seat import Seat
from tests.integration.conftest import open_showtime

CAP = 50
ROWS, COLS = 10, 20


class Lines(logging.Handler):
    def __init__(self):
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


async def test_full_ringbuffer_never_blocks_reserve_and_keeps_pending_tasks_at_the_cap(raw, settings):
    name = f"persistence-events-tiny-{uuid.uuid4().hex}"
    ringbuffer = await raw.get_ringbuffer(name)
    assert await ringbuffer.capacity() == 100
    await ringbuffer.add_all([f"filler-{i}" for i in range(100)])
    assert await ringbuffer.remaining_capacity() == 0
    lines = Lines()
    service_log = logging.getLogger("ticket-service")
    service_log.addHandler(lines)
    tuned = settings.model_copy(update={"persistence_ringbuffer": name, "max_pending_background_tasks": CAP, "shutdown_drain_seconds": 0.1})
    try:
        async with build_container(tuned, run_reapers=False) as replica:
            showtime_id = await open_showtime(raw, rows=ROWS, cols=COLS)
            runner = replica.extras["runner"]
            durations = []
            for row in range(1, ROWS + 1):
                for col in range(1, COLS + 1):
                    started = time.perf_counter()
                    await replica.reserve_seats.execute(showtime_id, f"user-{row}-{col}", [Seat(row, col)])
                    durations.append(time.perf_counter() - started)
            first = runner.statistics()
            await asyncio.sleep(3.2)
            later = runner.statistics()
            second_showtime = await open_showtime(raw, rows=1, cols=COLS)
            for col in range(1, COLS + 1):
                await replica.reserve_seats.execute(second_showtime, f"again-{col}", [Seat(1, col)])
            final = runner.statistics()
            print(f"[full-ringbuffer] reserve max {max(durations) * 1000:.1f} ms, median {sorted(durations)[len(durations) // 2] * 1000:.1f} ms; tasks {first} -> {later} -> {final}")
            assert len(durations) == ROWS * COLS
            assert max(durations) < 0.5, max(durations)
            assert max(first["pending"], later["pending"], final["pending"]) <= CAP
            assert later["pending"] >= CAP - 2
            assert first["dropped"] >= ROWS * COLS - CAP
            assert final["dropped"] - later["dropped"] >= COLS
            assert await ringbuffer.size() == 100
            assert sum("ringbuffer full" in message for message in lines.messages) >= 2 * later["pending"]
    finally:
        service_log.removeHandler(lines)
