import asyncio

from reservation.core.entities.events import SseEvent, SseEventType
from reservation.infrastructure.redis.event_publisher import QueuedRedisPublisher, backoff_delay


class FakePool:
    async def disconnect(self):
        return None


class FakeRedis:
    def __init__(self, fail_ping: bool = False, fail_sends: int = 0):
        self.fail_ping = fail_ping
        self.fail_sends = fail_sends
        self.sent: list[str] = []
        self.calls: list[tuple[str, int]] = []
        self.gate: asyncio.Event | None = None
        self.connection_pool = FakePool()

    async def ping(self):
        if self.fail_ping:
            raise ConnectionError("redis down")
        return True

    async def _deliver(self, kind: str, messages: list[str]):
        if self.gate is not None:
            await self.gate.wait()
        if self.fail_sends:
            self.fail_sends -= 1
            raise ConnectionError("connection lost")
        self.calls.append((kind, len(messages)))
        self.sent.extend(messages)

    async def publish(self, channel, message):
        await self._deliver("publish", [message])

    def pipeline(self, transaction):
        return FakePipeline(self)

    async def aclose(self):
        return None


class FakePipeline:
    def __init__(self, redis):
        self.redis = redis
        self.messages: list[str] = []

    def publish(self, channel, message):
        self.messages.append(message)

    async def execute(self):
        await self.redis._deliver("pipeline", self.messages)


class Connections:
    def __init__(self, *clients):
        self.clients = list(clients)
        self.made = 0

    def __call__(self):
        self.made += 1
        return self.clients.pop(0) if len(self.clients) > 1 else self.clients[0]


def event(index: int) -> SseEvent:
    return SseEvent(f"e{index}", SseEventType.SEATS_RELEASED, "*", "s1", index, 0, {"showtime_id": "s1", "index": index})


def indexes(redis: FakeRedis) -> list[int]:
    import json
    return [json.loads(message)["data"]["index"] for message in redis.sent]


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


async def test_events_keep_their_order_and_waiting_events_are_pipelined():
    redis = FakeRedis()
    redis.gate = asyncio.Event()
    publisher = QueuedRedisPublisher(Connections(redis), "events", 100)
    await publisher.start()
    publisher.publish(event(0))
    await settle()
    for index in range(1, 10):
        publisher.publish(event(index))
    await settle()
    redis.gate.set()
    await settle()
    assert indexes(redis) == list(range(10))
    assert redis.calls == [("publish", 1), ("pipeline", 9)]
    assert publisher.statistics()["published"] == 10
    await publisher.stop(1)


async def test_a_full_queue_drops_and_counts_without_blocking():
    redis = FakeRedis()
    redis.gate = asyncio.Event()
    publisher = QueuedRedisPublisher(Connections(redis), "events", 5)
    await publisher.start()
    publisher.publish(event(0))
    await settle()
    for index in range(1, 9):
        publisher.publish(event(index))
    stats = publisher.statistics()
    assert stats["queued"] == 5 and stats["dropped_full"] == 3
    redis.gate.set()
    await settle()
    assert indexes(redis) == [0, 1, 2, 3, 4, 5]
    await publisher.stop(1)


async def test_a_lost_connection_drops_queued_events_and_reconnects_with_backoff():
    delays: list[float] = []
    reconnect = asyncio.Event()

    async def sleep(seconds):
        delays.append(seconds)
        if len(delays) == 1:
            await reconnect.wait()
        await asyncio.sleep(0)

    broken = FakeRedis(fail_sends=1)
    down = FakeRedis(fail_ping=True)
    healthy = FakeRedis()
    connections = Connections(broken, down, down, down, down, down, down, healthy)
    publisher = QueuedRedisPublisher(connections, "events", 100, sleep=sleep)
    await publisher.start()
    broken.gate = asyncio.Event()
    for index in range(4):
        publisher.publish(event(index))
    await settle()
    broken.gate.set()
    await settle()
    assert publisher.statistics()["connected"] is False
    publisher.publish(event(99))
    reconnect.set()
    for _ in range(20):
        await settle()
        if publisher.statistics()["connected"]:
            break
    stats = publisher.statistics()
    assert stats["dropped_disconnected"] >= 5
    assert delays[:7] == [1, 2, 4, 8, 16, 30, 30]
    assert stats["connected"] is True and stats["reconnects"] == 1
    publisher.publish(event(7))
    await settle()
    assert indexes(healthy) == [7]
    await publisher.stop(1)


async def test_publishing_before_the_first_connection_is_dropped_and_counted():
    publisher = QueuedRedisPublisher(Connections(FakeRedis(fail_ping=True)), "events", 10, sleep=lambda _: asyncio.sleep(0))
    publisher.publish(event(1))
    assert publisher.statistics()["dropped_disconnected"] == 1
    await publisher.stop(0)


def test_backoff_schedule():
    assert [backoff_delay(attempt) for attempt in range(8)] == [1, 2, 4, 8, 16, 30, 30, 30]
