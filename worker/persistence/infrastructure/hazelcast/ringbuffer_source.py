import asyncio

from hazelcast.errors import HazelcastTimeoutError, OperationTimeoutError
from hazelcast.internal.asyncio_proxy.ringbuffer import Ringbuffer

from persistence.core.entities.events import ReadBatch
from persistence.core.interfaces.event_source import EventSource
from persistence.core.interfaces.sleeper import Sleeper

IDLE_ERRORS = (OperationTimeoutError, HazelcastTimeoutError)


class RingbufferEventSource(EventSource):
    def __init__(self, ringbuffer: Ringbuffer):
        self._ringbuffer = ringbuffer

    async def read(self, from_sequence: int, max_count: int) -> ReadBatch:
        result = await self._ringbuffer.read_many(from_sequence, 1, max_count)
        return ReadBatch([(result.get_sequence(index), result[index]) for index in range(result.size)])


class AsyncioSleeper(Sleeper):
    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)
