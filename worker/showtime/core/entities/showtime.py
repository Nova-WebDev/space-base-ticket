from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from showtime.core.errors.errors import InvalidShowtime

MIN_DIMENSION = 1
MAX_DIMENSION = 50
MAX_TEXT_LENGTH = 200


class ShowtimeStatus(StrEnum):
    SCHEDULED = "scheduled"
    LOADING = "loading"
    OPEN = "open"


class SpaceStatus(StrEnum):
    LOADING = "loading"
    OPEN = "open"


@dataclass(frozen=True)
class ShowtimeDraft:
    title: str
    hall: str
    rows: int
    cols: int
    price: int
    sale_opens_at: datetime

    def validate(self) -> None:
        _require_text("title", self.title)
        _require_text("hall", self.hall)
        _require_int_range("rows", self.rows, MIN_DIMENSION, MAX_DIMENSION)
        _require_int_range("cols", self.cols, MIN_DIMENSION, MAX_DIMENSION)
        if not _is_int(self.price) or self.price <= 0:
            raise InvalidShowtime("price must be a positive integer", {"field": "price"})
        require_aware("sale_opens_at", self.sale_opens_at)


@dataclass(frozen=True)
class Showtime:
    id: str
    title: str
    hall: str
    rows: int
    cols: int
    price: int
    sale_opens_at: datetime
    status: ShowtimeStatus
    created_at: datetime
    updated_at: datetime

    @classmethod
    def schedule(cls, showtime_id: str, draft: ShowtimeDraft, now: datetime) -> "Showtime":
        return cls(
            id=showtime_id,
            title=draft.title,
            hall=draft.hall,
            rows=draft.rows,
            cols=draft.cols,
            price=draft.price,
            sale_opens_at=draft.sale_opens_at,
            status=ShowtimeStatus.SCHEDULED,
            created_at=now,
            updated_at=now,
        )


@dataclass(frozen=True)
class ShowtimeEntry:
    id: str
    title: str
    hall: str
    rows: int
    cols: int
    price: int
    status: SpaceStatus
    opened_at: int | None

    @classmethod
    def loading(cls, showtime: Showtime) -> "ShowtimeEntry":
        return cls(
            id=showtime.id,
            title=showtime.title,
            hall=showtime.hall,
            rows=showtime.rows,
            cols=showtime.cols,
            price=showtime.price,
            status=SpaceStatus.LOADING,
            opened_at=None,
        )

    def opened(self, now_ms: int) -> "ShowtimeEntry":
        return replace(self, status=SpaceStatus.OPEN, opened_at=now_ms)


@dataclass(frozen=True)
class StoredShowtimeEntry:
    entry: ShowtimeEntry
    token: object


@dataclass(frozen=True)
class ShowtimeView:
    showtime: Showtime
    hazelcast_status: SpaceStatus | None


def require_aware(field: str, value: datetime) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise InvalidShowtime(f"{field} must be a timezone-aware timestamp", {"field": field})


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_int_range(field: str, value: object, low: int, high: int) -> None:
    if not _is_int(value) or not low <= value <= high:
        raise InvalidShowtime(f"{field} must be an integer from {low} to {high}", {"field": field})


def _require_text(field: str, value: object) -> None:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT_LENGTH:
        raise InvalidShowtime(f"{field} must be a non-empty string of at most {MAX_TEXT_LENGTH} characters", {"field": field})
