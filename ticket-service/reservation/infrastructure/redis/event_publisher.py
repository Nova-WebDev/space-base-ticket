import asyncio
import json
from collections.abc import Awaitable, Callable

import redis.asyncio as redis

from app.kernel.timefmt import ms_to_iso
from app.logger import logger
from reservation.core.entities.events import SseEvent
from reservation.core.interfaces.event_publisher import EventPublisher

BACKOFF_SECONDS = (1, 2, 4, 8, 16)
BACKOFF_CAP_SECONDS = 30
PIPELINE_MAX = 500


def backoff_delay(attempt: int) -> int:
    return BACKOFF_SECONDS[attempt] if attempt < len(BACKOFF_SECONDS) else BACKOFF_CAP_SECONDS


def envelope(event: SseEvent) -> dict:
    return {
        "targets": [event.target],
        "event": event.type.value,
        "scope": f"showtime:{event.showtime_id}",
        "meta": {"event_id": event.event_id, "type": event.type.value, "occurred_at": ms_to_iso(event.occurred_at), "version": event.version},
        "data": event.data,
    }


class QueuedRedisPublisher(EventPublisher):
    def __init__(self, connect: Callable[[], redis.Redis], channel: str, max_queued: int, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep):
        self._connect = connect
        self._channel = channel
        self._queue: asyncio.Queue[str] = asyncio.Queue(maxsize=max_queued)
        self._max_queued = max_queued
        self._sleep = sleep
        self._client: redis.Redis | None = None
        self._connected = False
        self._accepting = True
        self._task: asyncio.Task | None = None
        self._published = 0
        self._dropped_full = 0
        self._dropped_disconnected = 0
        self._reconnects = 0

    def publish(self, event: SseEvent) -> None:
        if not self._accepting or not self._connected:
            self._dropped_disconnected += 1
            logger.error(f"[sse] dropped {event.type} {event.event_id}: publisher not connected ({self._dropped_disconnected} dropped while disconnected)")
            return
        try:
            self._queue.put_nowait(json.dumps(envelope(event), separators=(",", ":")))
        except asyncio.QueueFull:
            self._dropped_full += 1
            logger.error(f"[sse] dropped {event.type} {event.event_id}: queue full ({self._max_queued}); {self._dropped_full} dropped at the bound")

    def statistics(self) -> dict:
        return {
            "queued": self._queue.qsize(),
            "max_queued": self._max_queued,
            "connected": self._connected,
            "published": self._published,
            "dropped_full": self._dropped_full,
            "dropped_disconnected": self._dropped_disconnected,
            "reconnects": self._reconnects,
        }

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="sse-publisher")
        for _ in range(50):
            if self._connected:
                return
            await asyncio.sleep(0.02)

    async def stop(self, timeout_s: float) -> None:
        self._accepting = False
        deadline = asyncio.get_running_loop().time() + timeout_s
        while self._connected and not self._queue.empty() and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.01)
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        await self._close()

    async def _run(self) -> None:
        attempt = 0
        while True:
            batch: list[str] = []
            try:
                self._client = self._connect()
                await self._client.ping()
                self._connected = True
                if attempt:
                    self._reconnects += 1
                    logger.info(f"[sse] publisher reconnected after {attempt} attempts")
                attempt = 0
                while True:
                    batch = [await self._queue.get()]
                    while len(batch) < PIPELINE_MAX and not self._queue.empty():
                        batch.append(self._queue.get_nowait())
                    await self._send(batch)
                    self._published += len(batch)
                    batch = []
            except asyncio.CancelledError:
                raise
            except Exception as error:
                lost = len(batch) + self._discard_queued()
                self._connected = False
                self._dropped_disconnected += lost
                logger.error(f"[sse] publisher disconnected: {error!r}; {lost} queued events dropped; retrying in {backoff_delay(attempt)} s")
                await self._close()
                await self._sleep(backoff_delay(attempt))
                attempt += 1

    async def _send(self, batch: list[str]) -> None:
        if len(batch) == 1:
            await self._client.publish(self._channel, batch[0])
            return
        pipe = self._client.pipeline(transaction=False)
        for message in batch:
            pipe.publish(self._channel, message)
        await pipe.execute()

    def _discard_queued(self) -> int:
        discarded = 0
        while not self._queue.empty():
            self._queue.get_nowait()
            discarded += 1
        return discarded

    async def _close(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            try:
                await client.aclose()
                await client.connection_pool.disconnect()
            except Exception as error:
                logger.error(f"[sse] closing the publisher connection failed: {error!r}")
