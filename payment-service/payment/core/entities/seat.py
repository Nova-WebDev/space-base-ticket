from dataclasses import dataclass
from enum import StrEnum

AVAILABLE_VALUE = "A"
SOLD_VALUE = "S"


@dataclass(frozen=True, order=True)
class Seat:
    row: int
    col: int

    def as_dict(self) -> dict:
        return {"row": self.row, "col": self.col}


class SeatState(StrEnum):
    AVAILABLE = "available"
    HELD = "held"
    SOLD = "sold"
    UNAVAILABLE = "unavailable"

    @classmethod
    def of(cls, value: str | None) -> "SeatState":
        if value is None:
            return cls.UNAVAILABLE
        if value == AVAILABLE_VALUE:
            return cls.AVAILABLE
        if value == SOLD_VALUE:
            return cls.SOLD
        return cls.HELD


@dataclass(frozen=True)
class SeatView:
    seat: Seat
    state: SeatState
