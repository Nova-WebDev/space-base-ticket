from abc import ABC, abstractmethod

from reservation.core.entities.events import SseEvent


class EventPublisher(ABC):
    @abstractmethod
    def publish(self, event: SseEvent) -> None: ...
