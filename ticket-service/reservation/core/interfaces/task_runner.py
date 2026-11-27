from abc import ABC, abstractmethod
from collections.abc import Coroutine


class TaskRunner(ABC):
    @abstractmethod
    def spawn(self, work: Coroutine, name: str) -> None: ...
