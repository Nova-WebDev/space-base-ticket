import asyncio
import json
import logging
import time
import uuid

import redis.asyncio as redis

from di.container import build_container
from reservation.core.entities.seat import Seat
from tests.integration.conftest import open_showtime

PERSISTENCE_CAP = 50
ROWS, COLS = 10, 20


class Lines(logging.Handler):
    def __init__(self):
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


async def _held_events(pubsub, showtime_ids: set[str], expected: int, timeout_s: float) -> int:
    seen = 0
    deadline = time.monotonic() + timeout_s
    while seen < expected and time.monotonic() < deadline:
        message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.5)
        if message is None:
            continue
        event = json.loads(message["data"])
        if event["event"] == "seats.held" and event["data"]["showtime_id"] in showtime_ids:
            seen += 1
    return seen


async def test_full_ringbuffer_never_blocks_reserve_and_never_stops_sse(raw, settings):
    name = f"persistence-events-tiny-{uuid.uuid4().hex}"
    ringbuffer = await raw.get_ringbuffer(name)
    assert await ringbuffer.capacity() == 100
    await ringbuffer.add_all([f"filler-{i}" for i in range(100)])
    assert await ringbuffer.remaining_capacity() == 0
    subscriber = redis.from_url(settings.redis_url, decode_responses=True)
    pubsub = subscriber.pubsub()
    await pubsub.subscribe(settings.event_channel)
    lines = Lines()
    service_log = logging.getLogger("ticket-service")
    service_log.addHandler(lines)
    tuned = settings.model_copy(update={"persistence_ringbuffer": name, "max_pending_persistence_tasks": PERSISTENCE_CAP, "shutdown_drain_seconds": 0.1})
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
            first_held = await _held_events(pubsub, {showtime_id}, ROWS * COLS, timeout_s=10)
            first = runner.statistics()
            await asyncio.sleep(3.2)
            later = runner.statistics()
            second_showtime = await open_showtime(raw, rows=1, cols=COLS)
            for col in range(1, COLS + 1):
                await replica.reserve_seats.execute(second_showtime, f"again-{col}", [Seat(1, col)])
            second_held = await _held_events(pubsub, {second_showtime}, COLS, timeout_s=10)
            final = runner.statistics()
            print(f"[full-ringbuffer] reserve max {max(durations) * 1000:.1f} ms, median {sorted(durations)[len(durations) // 2] * 1000:.1f} ms; "
                  f"seats.held published {first_held}/{ROWS * COLS} then {second_held}/{COLS}; tasks {first} -> {later} -> {final}")
            assert len(durations) == ROWS * COLS
            assert max(durations) < 0.5, max(durations)
            assert max(stats["pending"] for stats in (first, later, final)) <= PERSISTENCE_CAP
            assert later["pending"] == PERSISTENCE_CAP
            assert first["dropped"] == ROWS * COLS - PERSISTENCE_CAP
            assert final["dropped"] - later["dropped"] == COLS
            assert first_held == ROWS * COLS and second_held == COLS
            sse = replica.extras["publisher"].statistics()
            assert sse["dropped_full"] == 0 and sse["dropped_disconnected"] == 0 and sse["published"] >= ROWS * COLS + COLS
            assert await ringbuffer.size() == 100
            assert sum("ringbuffer full" in message for message in lines.messages) >= 2 * PERSISTENCE_CAP
    finally:
        service_log.removeHandler(lines)
        await pubsub.aclose()
        await subscriber.aclose()
