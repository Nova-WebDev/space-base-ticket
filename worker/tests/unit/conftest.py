from datetime import UTC, datetime, timedelta

import pytest

from showtime.core.entities.showtime import ShowtimeDraft
from tests.unit.fakes import Crashes, FakeClock, FakeIds, InMemoryShowtimeRepository, InMemoryShowtimeSpace


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def ids() -> FakeIds:
    return FakeIds()


@pytest.fixture
def crashes() -> Crashes:
    return Crashes()


@pytest.fixture
def repository(crashes) -> InMemoryShowtimeRepository:
    return InMemoryShowtimeRepository(crashes)


@pytest.fixture
def space(crashes) -> InMemoryShowtimeSpace:
    return InMemoryShowtimeSpace(crashes)


def draft(sale_opens_at: datetime | None = None, **overrides) -> ShowtimeDraft:
    values = {
        "title": "Dune",
        "hall": "Hall 1",
        "rows": 3,
        "cols": 4,
        "price": 1_500_000,
        "sale_opens_at": sale_opens_at or datetime(2025, 11, 27, 8, 0, tzinfo=UTC),
    }
    values.update(overrides)
    return ShowtimeDraft(**values)


def later(clock: FakeClock, seconds: int) -> datetime:
    return clock.now() + timedelta(seconds=seconds)
