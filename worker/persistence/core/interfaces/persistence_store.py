from abc import ABC, abstractmethod

from persistence.core.entities.events import ApplyReport, PersistenceEvent, UnreadableItem


class PersistenceStore(ABC):
    @abstractmethod
    async def load_offset(self, consumer: str) -> int: ...

    @abstractmethod
    async def apply(self, consumer: str, events: list[PersistenceEvent], unreadable: list[UnreadableItem], last_sequence: int, reset_offset: bool = False) -> ApplyReport: ...
