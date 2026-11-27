import asyncio
import logging

from persistence.core.entities.events import ApplyReport, MalformedEvent, ReadBatch, UnreadableItem, parse_item
from persistence.core.interfaces.event_source import EventSource
from persistence.core.interfaces.persistence_store import PersistenceStore
from persistence.core.interfaces.sleeper import Sleeper

log = logging.getLogger("worker")

BACKOFF_SECONDS = (1, 2, 4, 8, 16)
BACKOFF_CAP_SECONDS = 30
NO_OFFSET = -1


def backoff_delay(attempt: int) -> int:
    return BACKOFF_SECONDS[attempt] if attempt < len(BACKOFF_SECONDS) else BACKOFF_CAP_SECONDS


class ConsumePersistenceEvents:
    def __init__(self, source: EventSource, store: PersistenceStore, sleeper: Sleeper, consumer: str, batch_max: int, idle_errors: tuple[type[Exception], ...] = ()):
        self._source = source
        self._store = store
        self._sleeper = sleeper
        self._consumer = consumer
        self._batch_max = batch_max
        self._idle_errors = idle_errors
        self.last_sequence: int | None = None
        self.gaps: list[int] = []
        self.regressions: list[tuple[int, int]] = []

    async def load(self) -> int:
        attempt = 0
        while True:
            try:
                self.last_sequence = await self._store.load_offset(self._consumer)
                return self.last_sequence
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("[consumer] could not load the stored offset; retrying")
                await self._sleeper.sleep(backoff_delay(attempt))
                attempt += 1

    async def run_forever(self) -> None:
        await self.load()
        read_failures = 0
        while True:
            try:
                batch = await self._source.read(self.last_sequence + 1, self._batch_max)
            except asyncio.CancelledError:
                raise
            except self._idle_errors:
                continue
            except Exception:
                log.exception("[consumer] reading the ringbuffer failed; retrying")
                await self._sleeper.sleep(backoff_delay(read_failures))
                read_failures += 1
                continue
            read_failures = 0
            await self.apply(batch)

    async def apply(self, batch: ReadBatch) -> ApplyReport:
        expected = self.last_sequence + 1
        if batch.first_sequence > expected:
            gap = batch.first_sequence - expected
            self.gaps.append(gap)
            log.error(f"[consumer] {gap} persistence events expired unread (expected sequence {expected}, ringbuffer starts at {batch.first_sequence}); continuing from the head")
        regressed = batch.first_sequence < expected
        if regressed:
            self.regressions.append((expected, batch.first_sequence))
            log.critical(f"[consumer] ringbuffer sequence went backwards (expected {expected}, got {batch.first_sequence}); the cluster lost the ringbuffer. Consuming from the new sequence; earlier unconsumed events are lost (design §13)")
        events, unreadable = [], []
        for sequence, raw in batch.items:
            try:
                events.append(parse_item(sequence, raw))
            except MalformedEvent as error:
                unreadable.append(UnreadableItem(sequence, raw, error.message))
        attempt = 0
        while True:
            try:
                report = await self._store.apply(self._consumer, events, unreadable, batch.last_sequence, regressed)
                break
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception(f"[consumer] applying batch {batch.first_sequence}..{batch.last_sequence} failed; retrying the same batch")
                await self._sleeper.sleep(backoff_delay(attempt))
                attempt += 1
        for double_sale in report.double_sales:
            log.critical(f"[consumer] DOUBLE SALE detected: {double_sale}")
        self.last_sequence = batch.last_sequence
        return report
