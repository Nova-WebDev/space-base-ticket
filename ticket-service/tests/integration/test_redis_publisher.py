import json

import redis.asyncio as redis

from reservation.core.entities.events import SseEvent, SseEventType
from reservation.infrastructure.redis.event_publisher import RedisEventPublisher


async def test_events_reach_the_gateway_channel(settings):
    channel = "events-it-ticket"
    client = redis.from_url(settings.redis_url, decode_responses=True)
    pubsub = client.pubsub()
    await pubsub.subscribe(channel)
    await pubsub.get_message(timeout=1)
    await RedisEventPublisher(client, channel).publish(SseEvent("e1", SseEventType.SEATS_SOLD, "*", "s1", 3, 0, {"showtime_id": "s1", "seats": []}))
    message = None
    for _ in range(50):
        message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.1)
        if message:
            break
    assert message is not None
    body = json.loads(message["data"])
    assert body["targets"] == ["*"] and body["event"] == "seats.sold" and body["meta"]["version"] == 3
    await pubsub.aclose()
    await client.aclose()
