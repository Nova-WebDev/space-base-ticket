from abc import ABC, abstractmethod

from payment.core.entities.events import SseEvent


class EventPublisher(ABC):
    @abstractmethod
    async def publish(self, event: SseEvent) -> None: ...
