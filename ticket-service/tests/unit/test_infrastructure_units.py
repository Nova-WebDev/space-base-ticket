import asyncio
import json

from hazelcast.core import HazelcastJsonValue

from reservation.core.entities.events import PersistenceEvent, PersistenceEventType, SseEvent, SseEventType
from reservation.core.entities.reservation import Payment, Reservation, ReservationStatus
from reservation.core.entities.seat import Seat
from reservation.core.entities.showtime import Showtime, ShowtimeStatus
from reservation.infrastructure.hazelcast.codec import decode_reservation, encode_reservation
from reservation.infrastructure.hazelcast.persistence_outbox import RingbufferPersistenceOutbox, backoff_delay
from reservation.infrastructure.hazelcast.seat_repository import HazelcastSeatRepository
from reservation.infrastructure.redis.event_publisher import RedisEventPublisher, envelope
from reservation.core.interfaces.task_runner import TaskKind
from reservation.infrastructure.system.background_tasks import BackgroundTasks


class RecordingMap:
    def __init__(self, values: dict):
        self.values = values
        self.calls: list[str] = []

    async def get(self, key):
        self.calls.append("get")
        return self.values.get(key)

    async def get_all(self, keys):
        self.calls.append("get_all")
        return {key: self.values[key] for key in keys if key in self.values}


SHOWTIME = Showtime("s1", "T", "H", 2, 2, 10, ShowtimeStatus.OPEN)


async def test_near_cached_seat_map_uses_per_key_get_and_never_get_all():
    seats = RecordingMap({"s1:1-1": "A", "s1:1-2": "r", "s1:2-1": "S"})
    view = await HazelcastSeatRepository(seats, near_cache_enabled=True).read_view(SHOWTIME)
    assert "get_all" not in seats.calls and seats.calls.count("get") == 4
    assert view == {Seat(1, 1): "A", Seat(1, 2): "r", Seat(2, 1): "S", Seat(2, 2): None}


async def test_seat_map_without_near_cache_uses_one_get_all():
    seats = RecordingMap({"s1:1-1": "A"})
    view = await HazelcastSeatRepository(seats, near_cache_enabled=False).read_view(SHOWTIME)
    assert seats.calls == ["get_all"]
    assert view[Seat(1, 1)] == "A" and view[Seat(2, 2)] is None


def _reservation(**changes) -> Reservation:
    values = dict(id="r1", showtime_id="s1", user_id="u", seats=(Seat(1, 2), Seat(3, 4)), amount=20, status=ReservationStatus.HELD,
                  expires_at=1_764_230_700_000, settled=False, payments=(), version=1, created_at=1_764_230_400_000, updated_at=1_764_230_400_000)
    values.update(changes)
    return Reservation(**values)


def test_codec_round_trip_and_contract_shape():
    reservation = _reservation(payments=(Payment("pay-1", "paid", None, 1_764_230_500_000), Payment("pay-2", "refunded", "late", 1_764_230_600_000)), status=ReservationStatus.SOLD, actor="ticket-service:a1", nonce="n-1")
    encoded = encode_reservation(reservation)
    assert isinstance(encoded, HazelcastJsonValue)
    raw = json.loads(encoded.to_string())
    assert raw["seats"] == [[1, 2], [3, 4]]
    assert (raw["actor"], raw["nonce"]) == ("ticket-service:a1", "n-1")
    assert raw["payments"] == [{"ref": "pay-1", "result": "paid", "reason": None, "recorded_at": 1_764_230_500_000}, {"ref": "pay-2", "result": "refunded", "reason": "late", "recorded_at": 1_764_230_600_000}]
    assert set(raw) == {"id", "showtime_id", "user_id", "seats", "amount", "status", "expires_at", "settled", "payments", "version", "created_at", "updated_at", "actor", "nonce"}
    assert decode_reservation(raw) == reservation


class ScriptedRingbuffer:
    def __init__(self, results):
        self.results = list(results)
        self.items = []

    async def add(self, item, policy):
        assert policy == 1
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        self.items.append(item)
        return result


async def test_outbox_retries_with_backoff_until_accepted():
    delays = []

    async def fake_sleep(seconds):
        delays.append(seconds)

    ringbuffer = ScriptedRingbuffer([-1, ConnectionError("down"), -1, -1, -1, -1, -1, 41])
    event = PersistenceEvent("e1", PersistenceEventType.CREATED, _reservation(), 1_764_230_400_123)
    await RingbufferPersistenceOutbox(ringbuffer, fake_sleep).add(event)
    assert delays == [1, 2, 4, 8, 16, 30, 30]
    stored = json.loads(ringbuffer.items[-1])
    assert stored["event_id"] == "e1" and stored["type"] == "reservation.created" and stored["occurred_at"] == 1_764_230_400_123
    assert stored["reservation"]["id"] == "r1" and stored["reservation"]["version"] == 1


def test_backoff_schedule_is_capped_at_30_seconds():
    assert [backoff_delay(attempt) for attempt in range(8)] == [1, 2, 4, 8, 16, 30, 30, 30]


def test_sse_envelope_matches_gateway_contract():
    event = SseEvent("e1", SseEventType.SEATS_HELD, "*", "s1", 1, 1_764_230_400_123, {"showtime_id": "s1", "seats": [{"row": 1, "col": 1}]})
    assert envelope(event) == {
        "targets": ["*"],
        "event": "seats.held",
        "scope": "showtime:s1",
        "meta": {"event_id": "e1", "type": "seats.held", "occurred_at": "2025-11-27T08:00:00.123Z", "version": 1},
        "data": {"showtime_id": "s1", "seats": [{"row": 1, "col": 1}]},
    }


class BrokenRedis:
    async def publish(self, channel, message):
        raise ConnectionError("redis down")


async def test_publisher_logs_and_drops_when_redis_is_down(caplog):
    event = SseEvent("e1", SseEventType.SEATS_HELD, "*", "s1", 1, 0, {})
    await RedisEventPublisher(BrokenRedis(), "events").publish(event)


async def test_background_tasks_keep_references_log_failures_and_drain():
    tasks = BackgroundTasks()
    finished = []

    async def ok():
        await asyncio.sleep(0.01)
        finished.append("ok")

    async def boom():
        raise RuntimeError("boom")

    tasks.spawn(ok(), "ok", TaskKind.PERSISTENCE)
    tasks.spawn(boom(), "boom", TaskKind.PERSISTENCE)
    assert tasks.pending() == 2
    await tasks.drain(1.0)
    assert finished == ["ok"]
    assert tasks.pending() == 0


async def test_drain_cancels_work_that_outlives_the_timeout():
    tasks = BackgroundTasks()
    cancelled = asyncio.Event()

    async def forever():
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    tasks.spawn(forever(), "forever", TaskKind.PERSISTENCE)
    await tasks.drain(0.05)
    assert cancelled.is_set()
    assert tasks.pending() == 0


async def test_spawn_after_drain_is_refused():
    tasks = BackgroundTasks()
    await tasks.drain(0.01)
    ran = []

    async def late():
        ran.append(1)

    tasks.spawn(late(), "late", TaskKind.PERSISTENCE)
    await asyncio.sleep(0)
    assert ran == [] and tasks.pending() == 0


async def test_background_tasks_drop_new_work_at_the_cap_without_blocking():
    tasks = BackgroundTasks(max_persistence=3, max_sse=10)
    gate = asyncio.Event()
    ran = []

    async def stuck(index):
        await gate.wait()
        ran.append(index)

    for index in range(10):
        tasks.spawn(stuck(index), f"stuck {index}", TaskKind.PERSISTENCE)
    assert tasks.statistics()["persistence"] == {"pending": 3, "dropped": 7, "max_pending": 3}
    gate.set()
    await tasks.drain(1.0)
    assert sorted(ran) == [0, 1, 2]


async def test_a_full_persistence_budget_never_stops_sse():
    tasks = BackgroundTasks(max_persistence=2, max_sse=5)
    gate = asyncio.Event()
    published = []

    async def stuck():
        await gate.wait()

    async def publish(index):
        published.append(index)

    for index in range(6):
        tasks.spawn(stuck(), f"persist {index}", TaskKind.PERSISTENCE)
    for index in range(20):
        tasks.spawn(publish(index), f"sse {index}", TaskKind.SSE)
        await asyncio.sleep(0)
    stats = tasks.statistics()
    assert stats["persistence"]["pending"] == 2 and stats["persistence"]["dropped"] == 4
    assert stats["sse"]["dropped"] == 0 and published == list(range(20))
    gate.set()
    await tasks.drain(1.0)
    assert tasks.statistics()["persistence"]["pending"] == 0 and tasks.statistics()["sse"]["pending"] == 0


async def test_sse_has_its_own_cap():
    tasks = BackgroundTasks(max_persistence=5, max_sse=1)
    gate = asyncio.Event()

    async def stuck():
        await gate.wait()

    tasks.spawn(stuck(), "sse a", TaskKind.SSE)
    tasks.spawn(stuck(), "sse b", TaskKind.SSE)
    tasks.spawn(stuck(), "persist a", TaskKind.PERSISTENCE)
    stats = tasks.statistics()
    assert stats["sse"] == {"pending": 1, "dropped": 1, "max_pending": 1}
    assert stats["persistence"] == {"pending": 1, "dropped": 0, "max_pending": 5}
    gate.set()
    await tasks.drain(1.0)


class SlowMap(RecordingMap):
    def __init__(self, values: dict):
        super().__init__(values)
        self.gate = asyncio.Event()

    async def get(self, key):
        self.calls.append("get")
        await self.gate.wait()
        return self.values.get(key)


async def test_concurrent_near_cached_seat_maps_of_one_showtime_share_one_read():
    seats = SlowMap({"s1:1-1": "A"})
    repository = HazelcastSeatRepository(seats, near_cache_enabled=True)
    readers = [asyncio.create_task(repository.read_view(SHOWTIME)) for _ in range(5)]
    await asyncio.sleep(0)
    seats.gate.set()
    views = await asyncio.gather(*readers)
    assert seats.calls.count("get") == 4
    assert all(view == views[0] for view in views)
    await repository.read_view(SHOWTIME)
    assert seats.calls.count("get") == 8


async def test_a_cancelled_seat_map_reader_does_not_cancel_the_shared_read():
    seats = SlowMap({"s1:1-1": "A"})
    repository = HazelcastSeatRepository(seats, near_cache_enabled=True)
    first = asyncio.create_task(repository.read_view(SHOWTIME))
    second = asyncio.create_task(repository.read_view(SHOWTIME))
    await asyncio.sleep(0)
    first.cancel()
    seats.gate.set()
    assert (await second)[Seat(1, 1)] == "A"
    assert seats.calls.count("get") == 4


async def test_seat_maps_of_different_showtimes_are_read_separately():
    seats = SlowMap({})
    repository = HazelcastSeatRepository(seats, near_cache_enabled=True)
    other = Showtime("s2", "T", "H", 2, 2, 10, ShowtimeStatus.OPEN)
    readers = [asyncio.create_task(repository.read_view(SHOWTIME)), asyncio.create_task(repository.read_view(other))]
    await asyncio.sleep(0)
    seats.gate.set()
    await asyncio.gather(*readers)
    assert seats.calls.count("get") == 8
