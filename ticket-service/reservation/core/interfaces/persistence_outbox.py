from abc import ABC, abstractmethod

from reservation.core.entities.events import PersistenceEvent


class PersistenceOutbox(ABC):
    @abstractmethod
    async def add(self, event: PersistenceEvent) -> None: ...
