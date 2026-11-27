from abc import ABC, abstractmethod

from persistence.core.entities.events import ReadBatch


class EventSource(ABC):
    @abstractmethod
    async def read(self, from_sequence: int, max_count: int) -> ReadBatch: ...
