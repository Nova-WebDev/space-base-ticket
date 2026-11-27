import json

import redis.asyncio as redis

from app.kernel.timefmt import ms_to_iso
from app.logger import logger
from reservation.core.entities.events import SseEvent
from reservation.core.interfaces.event_publisher import EventPublisher


def envelope(event: SseEvent) -> dict:
    return {
        "targets": [event.target],
        "event": event.type.value,
        "scope": f"showtime:{event.showtime_id}",
        "meta": {"event_id": event.event_id, "type": event.type.value, "occurred_at": ms_to_iso(event.occurred_at), "version": event.version},
        "data": event.data,
    }


class RedisEventPublisher(EventPublisher):
    def __init__(self, client: redis.Redis, channel: str):
        self._client = client
        self._channel = channel

    async def publish(self, event: SseEvent) -> None:
        try:
            await self._client.publish(self._channel, json.dumps(envelope(event), separators=(",", ":")))
        except Exception as error:
            logger.error(f"[sse] dropped {event.type} {event.event_id}: {error!r}")
