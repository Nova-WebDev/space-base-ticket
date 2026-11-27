import asyncio
import json
from collections.abc import Awaitable, Callable

from hazelcast.internal.asyncio_proxy.ringbuffer import Ringbuffer
from hazelcast.proxy.ringbuffer import OVERFLOW_POLICY_FAIL

from app.logger import logger
from reservation.core.entities.events import PersistenceEvent
from reservation.core.interfaces.persistence_outbox import PersistenceOutbox
from reservation.infrastructure.hazelcast.codec import reservation_to_dict

BACKOFF_SECONDS = (1, 2, 4, 8, 16)
BACKOFF_CAP_SECONDS = 30
RINGBUFFER_FULL = -1


def backoff_delay(attempt: int) -> int:
    return BACKOFF_SECONDS[attempt] if attempt < len(BACKOFF_SECONDS) else BACKOFF_CAP_SECONDS


def encode_persistence_event(event: PersistenceEvent) -> str:
    return json.dumps({
        "event_id": event.event_id,
        "type": event.type.value,
        "reservation": reservation_to_dict(event.reservation),
        "occurred_at": event.occurred_at,
    }, separators=(",", ":"))


class RingbufferPersistenceOutbox(PersistenceOutbox):
    def __init__(self, ringbuffer: Ringbuffer, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep):
        self._ringbuffer = ringbuffer
        self._sleep = sleep

    async def add(self, event: PersistenceEvent) -> None:
        item = encode_persistence_event(event)
        attempt = 0
        while True:
            try:
                if await self._ringbuffer.add(item, OVERFLOW_POLICY_FAIL) != RINGBUFFER_FULL:
                    return
                logger.error(f"[outbox] ringbuffer full; {event.type} {event.reservation.id} will be retried")
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.error(f"[outbox] add failed for {event.type} {event.reservation.id}: {error!r}")
            await self._sleep(backoff_delay(attempt))
            attempt += 1
