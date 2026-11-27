import time
import uuid

from reservation.core.interfaces.clock import Clock
from reservation.core.interfaces.id_generator import IdGenerator


class SystemClock(Clock):
    def now_ms(self) -> int:
        return time.time_ns() // 1_000_000


class UuidGenerator(IdGenerator):
    def new_id(self) -> str:
        return str(uuid.uuid7())
