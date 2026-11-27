from datetime import datetime, timedelta, timezone

import pytest

from showtime.core.errors.errors import InvalidShowtime
from showtime.core.use_cases.create_showtime import CreateShowtime
from tests.unit.conftest import draft


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"rows": 0}, "rows"),
        ({"rows": 51}, "rows"),
        ({"cols": 0}, "cols"),
        ({"cols": 51}, "cols"),
        ({"rows": True}, "rows"),
        ({"price": 0}, "price"),
        ({"price": -5}, "price"),
        ({"title": "  "}, "title"),
        ({"hall": ""}, "hall"),
        ({"title": "x" * 201}, "title"),
        ({"sale_opens_at": datetime(2026, 1, 1, 10, 0)}, "sale_opens_at"),
    ],
)
async def test_create_rejects_invalid_fields(repository, clock, ids, overrides, field):
    with pytest.raises(InvalidShowtime) as raised:
        await CreateShowtime(repository, clock, ids).execute(draft(**overrides))
    assert raised.value.details["field"] == field
    assert raised.value.code == "INVALID_SHOWTIME"
    assert raised.value.status_code == 400
    assert repository.rows == {}


@pytest.mark.parametrize("dimension", [1, 50])
async def test_create_accepts_dimension_bounds(repository, clock, ids, dimension):
    showtime = await CreateShowtime(repository, clock, ids).execute(draft(rows=dimension, cols=dimension))
    assert showtime.rows == dimension and showtime.cols == dimension


async def test_create_stores_scheduled_showtime(repository, clock, ids):
    opens = datetime(2026, 1, 1, 10, 0, tzinfo=timezone(timedelta(hours=3, minutes=30)))
    showtime = await CreateShowtime(repository, clock, ids).execute(draft(sale_opens_at=opens))
    assert showtime.status.value == "scheduled"
    assert showtime.sale_opens_at == opens
    assert showtime.created_at == clock.now()
    assert repository.rows[showtime.id] == showtime
