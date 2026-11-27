from datetime import datetime

import pytest

from showtime.core.errors.errors import InvalidShowtime, ShowtimeAlreadyLoading, ShowtimeNotFound
from showtime.core.use_cases.create_showtime import CreateShowtime
from showtime.core.use_cases.get_showtime import GetShowtime
from showtime.core.use_cases.load_due_showtimes import LoadDueShowtimes
from showtime.core.use_cases.reschedule_showtime import RescheduleShowtime
from tests.unit.conftest import draft, later


async def test_reschedule_scheduled_showtime(repository, clock, ids):
    created = await CreateShowtime(repository, clock, ids).execute(draft(sale_opens_at=later(clock, 60)))
    clock.advance(1000)
    updated = await RescheduleShowtime(repository, clock).execute(created.id, later(clock, 600))
    assert updated.sale_opens_at == later(clock, 600)
    assert updated.updated_at == clock.now()


async def test_reschedule_unknown_or_malformed_id_is_not_found(repository, clock):
    with pytest.raises(ShowtimeNotFound):
        await RescheduleShowtime(repository, clock).execute("0193a1c2-0000-7000-8000-000000000000", later(clock, 1))
    with pytest.raises(ShowtimeNotFound):
        await RescheduleShowtime(repository, clock).execute("not-a-uuid", later(clock, 1))


async def test_reschedule_requires_aware_timestamp(repository, clock, ids):
    created = await CreateShowtime(repository, clock, ids).execute(draft(sale_opens_at=later(clock, 60)))
    with pytest.raises(InvalidShowtime):
        await RescheduleShowtime(repository, clock).execute(created.id, datetime(2026, 1, 1))


async def test_reschedule_after_loading_started_is_conflict(repository, space, clock, ids):
    created = await CreateShowtime(repository, clock, ids).execute(draft(sale_opens_at=later(clock, -1)))
    await LoadDueShowtimes(repository, space, clock).execute()
    with pytest.raises(ShowtimeAlreadyLoading) as raised:
        await RescheduleShowtime(repository, clock).execute(created.id, later(clock, 600))
    assert raised.value.status_code == 409
    assert raised.value.details["status"] == "open"


async def test_get_showtime_reports_both_statuses(repository, space, clock, ids):
    created = await CreateShowtime(repository, clock, ids).execute(draft(sale_opens_at=later(clock, -1)))
    before = await GetShowtime(repository, space).execute(created.id)
    assert before.showtime.status.value == "scheduled" and before.hazelcast_status is None
    await LoadDueShowtimes(repository, space, clock).execute()
    after = await GetShowtime(repository, space).execute(created.id)
    assert after.showtime.status.value == "open" and after.hazelcast_status.value == "open"


async def test_get_unknown_showtime_is_not_found(repository, space):
    with pytest.raises(ShowtimeNotFound):
        await GetShowtime(repository, space).execute("0193a1c2-0000-7000-8000-000000000000")
