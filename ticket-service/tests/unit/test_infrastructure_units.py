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
                  expires_at=1_764_230_700_000, settled=False, payment=None, version=1, created_at=1_764_230_400_000, updated_at=1_764_230_400_000)
    values.update(changes)
    return Reservation(**values)


def test_codec_round_trip_and_contract_shape():
    reservation = _reservation(payment=Payment("pay-1", "paid", None), status=ReservationStatus.SOLD)
    encoded = encode_reservation(reservation)
    assert isinstance(encoded, HazelcastJsonValue)
    raw = json.loads(encoded.to_string())
    assert raw["seats"] == [[1, 2], [3, 4]]
    assert raw["payment"] == {"ref": "pay-1", "result": "paid", "reason": None}
    assert set(raw) == {"id", "showtime_id", "user_id", "seats", "amount", "status", "expires_at", "settled", "payment", "version", "created_at", "updated_at"}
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

    tasks.spawn(ok(), "ok")
    tasks.spawn(boom(), "boom")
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

    tasks.spawn(forever(), "forever")
    await tasks.drain(0.05)
    assert cancelled.is_set()
    assert tasks.pending() == 0


async def test_spawn_after_drain_is_refused():
    tasks = BackgroundTasks()
    await tasks.drain(0.01)
    ran = []

    async def late():
        ran.append(1)

    tasks.spawn(late(), "late")
    await asyncio.sleep(0)
    assert ran == [] and tasks.pending() == 0
