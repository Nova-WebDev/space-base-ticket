import time
from abc import ABC, abstractmethod
from datetime import UTC, datetime


class Clock(ABC):
    @abstractmethod
    def now_ms(self) -> int: ...

    def now(self) -> datetime:
        return datetime.fromtimestamp(self.now_ms() / 1000, UTC)


class SystemClock(Clock):
    def now_ms(self) -> int:
        return time.time_ns() // 1_000_000
