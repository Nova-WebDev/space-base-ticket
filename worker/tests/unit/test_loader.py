import json

import pytest

from showtime.core.use_cases.create_showtime import CreateShowtime
from showtime.core.use_cases.load_due_showtimes import LoadDueShowtimes
from tests.unit.conftest import draft, later

STEPS = ["claim_loading", "put_loading", "fill_seats", "open", "mark_open"]


async def _create(repository, clock, ids, seconds_from_now: int, **overrides):
    return await CreateShowtime(repository, clock, ids).execute(draft(sale_opens_at=later(clock, seconds_from_now), **overrides))


def _assert_fully_open(repository, space, showtime):
    assert repository.rows[showtime.id].status.value == "open"
    entry = json.loads(space.showtimes[showtime.id])
    assert entry["status"] == "open"
    assert entry["opened_at"] is not None
    keys = [k for k in space.seats if k.startswith(f"{showtime.id}:")]
    assert len(keys) == showtime.rows * showtime.cols
    assert all(space.seats[k] == "A" for k in keys)


async def test_showtime_not_due_is_not_loaded(repository, space, clock, ids):
    showtime = await _create(repository, clock, ids, 60)
    report = await LoadDueShowtimes(repository, space, clock).execute()
    assert report.opened == []
    assert showtime.id not in space.showtimes
    assert space.seats == {}
    assert repository.rows[showtime.id].status.value == "scheduled"


async def test_due_showtime_opens_with_every_seat_available(repository, space, clock, ids):
    showtime = await _create(repository, clock, ids, 2)
    clock.advance(2000)
    report = await LoadDueShowtimes(repository, space, clock).execute()
    assert report.opened == [showtime.id]
    _assert_fully_open(repository, space, showtime)
    assert json.loads(space.showtimes[showtime.id])["opened_at"] == clock.now_ms()


async def test_seat_keys_use_showtime_prefix_format(repository, space, clock, ids):
    showtime = await _create(repository, clock, ids, -1, rows=2, cols=2)
    await LoadDueShowtimes(repository, space, clock).execute()
    assert sorted(space.seats) == sorted(f"{showtime.id}:{r}-{c}" for r in (1, 2) for c in (1, 2))


@pytest.mark.parametrize("step", STEPS)
async def test_rerun_after_crash_at_each_step_completes_the_load(repository, space, clock, ids, crashes, step):
    showtime = await _create(repository, clock, ids, -1)
    crashes.arm(step)
    first = await LoadDueShowtimes(repository, space, clock).execute()
    assert first.failed == [showtime.id]
    assert repository.rows[showtime.id].status.value != "open" or step == "mark_open"
    second = await LoadDueShowtimes(repository, space, clock).execute()
    assert second.failed == []
    assert showtime.id in second.opened + second.repaired
    _assert_fully_open(repository, space, showtime)


async def test_crash_after_open_only_repairs_postgres_and_never_rewrites_seats(repository, space, clock, ids, crashes):
    showtime = await _create(repository, clock, ids, -1)
    crashes.arm("mark_open")
    await LoadDueShowtimes(repository, space, clock).execute()
    held_key = f"{showtime.id}:1-1"
    space.seats[held_key] = "reservation-1"
    fills = space.fill_calls
    report = await LoadDueShowtimes(repository, space, clock).execute()
    assert report.repaired == [showtime.id]
    assert space.fill_calls == fills
    assert space.seats[held_key] == "reservation-1"
    assert repository.rows[showtime.id].status.value == "open"


async def test_open_showtime_is_not_selected_again(repository, space, clock, ids):
    showtime = await _create(repository, clock, ids, -1)
    await LoadDueShowtimes(repository, space, clock).execute()
    fills = space.fill_calls
    report = await LoadDueShowtimes(repository, space, clock).execute()
    assert report.opened == [] and report.repaired == []
    assert space.fill_calls == fills
    assert repository.rows[showtime.id].status.value == "open"


async def test_loader_does_nothing_without_the_lock(repository, space, clock, ids):
    showtime = await _create(repository, clock, ids, -1)
    repository.lock_available = False
    report = await LoadDueShowtimes(repository, space, clock).execute()
    assert report.lock_acquired is False
    assert showtime.id not in space.showtimes


async def test_one_failing_showtime_does_not_block_others(repository, space, clock, ids, crashes):
    first = await _create(repository, clock, ids, -10)
    second = await _create(repository, clock, ids, -5)
    crashes.arm("put_loading")
    report = await LoadDueShowtimes(repository, space, clock).execute()
    assert report.failed == [first.id]
    assert report.opened == [second.id]


async def test_open_cas_fails_if_entry_changed_after_read(repository, space, clock, ids):
    showtime = await _create(repository, clock, ids, -1)
    original_open = space.open

    async def concurrent_change_then_open(loading, opened):
        space.showtimes[showtime.id] = space.showtimes[showtime.id].replace('"title":"Dune"', '"title":"Changed"')
        return await original_open(loading, opened)

    space.open = concurrent_change_then_open
    report = await LoadDueShowtimes(repository, space, clock).execute()
    assert report.failed == [showtime.id]
    assert json.loads(space.showtimes[showtime.id])["status"] == "loading"
    assert repository.rows[showtime.id].status.value == "loading"
