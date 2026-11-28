import asyncio
import json
import uuid

import redis.asyncio as redis

from app.redis import single_connection_client
from reservation.core.entities.events import SseEvent, SseEventType
from reservation.infrastructure.redis.event_publisher import QueuedRedisPublisher

EVENTS = 300


async def test_queued_publisher_keeps_order_over_one_connection(settings):
    channel = f"events-it-{uuid.uuid4().hex[:8]}"
    name = f"sse-it-{uuid.uuid4().hex[:8]}"
    observer = redis.from_url(settings.redis_url, decode_responses=True)
    pubsub = observer.pubsub()
    await pubsub.subscribe(channel)
    await pubsub.get_message(timeout=1)
    publisher = QueuedRedisPublisher(lambda: single_connection_client(settings.redis_url, name), channel, 1000)
    await publisher.start()
    try:
        for index in range(EVENTS):
            publisher.publish(SseEvent(f"e{index}", SseEventType.SEATS_SOLD, "*", "s1", index, 0, {"showtime_id": "s1", "index": index}))
            if index % 50 == 0:
                await asyncio.sleep(0)
        received = []
        deadline = asyncio.get_running_loop().time() + 10
        while len(received) < EVENTS and asyncio.get_running_loop().time() < deadline:
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.1)
            if message:
                received.append(json.loads(message["data"]))
        clients = [client for client in await observer.client_list() if client.get("name") == name]
        stats = publisher.statistics()
        print(f"[publisher] received {len(received)}/{EVENTS}; connections named {name}: {len(clients)}; stats {stats}")
        assert [event["data"]["index"] for event in received] == list(range(EVENTS))
        assert received[0]["targets"] == ["*"] and received[0]["event"] == "seats.sold" and received[0]["meta"]["version"] == 0
        assert len(clients) == 1
        assert stats["published"] == EVENTS and stats["dropped_full"] == 0 and stats["dropped_disconnected"] == 0
    finally:
        await publisher.stop(1)
        await pubsub.aclose()
        await observer.aclose()
