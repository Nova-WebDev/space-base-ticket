import asyncio
import time

import pytest

from app.hazelcast import near_cache_statistics
from reservation.core.entities.seat import Seat
from reservation.core.errors.errors import SeatsUnavailable
from tests.integration.conftest import open_showtime


def _state(seat_map, row, col) -> str:
    return next(view.state.value for view in seat_map.seats if view.seat == Seat(row, col))


async def test_hold_through_replica_a_is_visible_on_replica_b_within_one_second(raw, replica_a, replica_b, settings):
    assert settings.near_cache_enabled is True
    showtime_id = await open_showtime(raw)
    warm = await replica_b.get_seat_map.execute(showtime_id)
    assert _state(warm, 2, 2) == "available"
    seats_b = await replica_b.extras["client"].get_map("seats")
    assert len(seats_b._near_cache) >= 20

    started = time.perf_counter()
    await replica_a.reserve_seats.execute(showtime_id, "alice", [Seat(2, 2)])
    observed = None
    while time.perf_counter() - started < 1.0:
        if _state(await replica_b.get_seat_map.execute(showtime_id), 2, 2) == "held":
            observed = time.perf_counter() - started
            break
        await asyncio.sleep(0.005)
    assert observed is not None, "replica B still showed the seat as available after 1 s"


async def test_repeated_seat_maps_are_served_from_the_near_cache(raw, replica_b):
    showtime_id = await open_showtime(raw, rows=10, cols=10)
    seats_b = await replica_b.extras["client"].get_map("seats")
    await replica_b.get_seat_map.execute(showtime_id)
    hits_before = seats_b._near_cache._hits
    await replica_b.get_seat_map.execute(showtime_id)
    await replica_b.get_seat_map.execute(showtime_id)
    assert seats_b._near_cache._hits - hits_before == 200


async def test_near_cache_statistics_report_hits_and_misses_of_a_seat_map(raw, replica_b):
    showtime_id = await open_showtime(raw, rows=10, cols=10)
    before = near_cache_statistics(replica_b.extras["client"])["seats"]
    await replica_b.get_seat_map.execute(showtime_id)
    await replica_b.get_seat_map.execute(showtime_id)
    after = near_cache_statistics(replica_b.extras["client"])["seats"]
    assert after["misses"] - before["misses"] == 100
    assert after["hits"] - before["hits"] == 100
    assert {"hits", "misses", "expirations", "invalidations", "owned_entry_count"} <= set(after)


async def test_poisoned_near_cache_never_decides_a_reservation(raw, replica_a, replica_b):
    showtime_id = await open_showtime(raw)
    await replica_a.reserve_seats.execute(showtime_id, "alice", [Seat(1, 1)])
    client_b = replica_b.extras["client"]
    seats_b = await client_b.get_map("seats")
    await replica_b.get_seat_map.execute(showtime_id)
    key_data = client_b._serialization_service.to_data(f"{showtime_id}:1-1")
    seats_b._near_cache[key_data] = "A"
    assert _state(await replica_b.get_seat_map.execute(showtime_id), 1, 1) == "available"
    with pytest.raises(SeatsUnavailable):
        await replica_b.reserve_seats.execute(showtime_id, "bob", [Seat(1, 1)])
    assert await (await raw.get_map("seats")).get(f"{showtime_id}:1-1") not in ("A", None)


async def test_near_cache_ttl_is_configured(replica_b, settings):
    seats_b = await replica_b.extras["client"].get_map("seats")
    assert seats_b._near_cache.time_to_live == settings.near_cache_ttl_seconds
