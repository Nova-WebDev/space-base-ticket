from abc import ABC, abstractmethod
from collections.abc import Coroutine
from enum import StrEnum


class TaskKind(StrEnum):
    PERSISTENCE = "persistence"
    SSE = "sse"


class TaskRunner(ABC):
    @abstractmethod
    def spawn(self, work: Coroutine, name: str, kind: TaskKind) -> None: ...
