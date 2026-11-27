from abc import ABC, abstractmethod

from payment.core.entities.events import PersistenceEvent


class PersistenceOutbox(ABC):
    @abstractmethod
    async def add(self, event: PersistenceEvent) -> None: ...
