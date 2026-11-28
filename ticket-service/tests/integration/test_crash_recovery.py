import asyncio
import json
import time
import uuid

from hazelcast.core import HazelcastJsonValue

from tests.integration.conftest import open_showtime

SETTLE_WAIT_S = 3.0


async def settled_entry(reservations, reservation_id: str) -> dict:
    deadline = time.monotonic() + SETTLE_WAIT_S
    while True:
        entry = (await reservations.get(reservation_id)).loads()
        if entry["settled"] or time.monotonic() > deadline:
            return entry
        await asyncio.sleep(0.02)


async def test_crash_mid_reserve_is_cleaned_up_by_the_reaper(raw, replica_a, settings):
    showtime_id = await open_showtime(raw)
    reservations = await raw.get_map(settings.reservations_map)
    seats = await raw.get_map("seats")
    reservation_id = str(uuid.uuid7())
    now = int(time.time() * 1000)
    entry = {"id": reservation_id, "showtime_id": showtime_id, "user_id": "alice", "seats": [[1, 1], [1, 2], [1, 3]], "amount": 3000,
             "status": "held", "expires_at": now + 300, "settled": False, "payments": [], "version": 1, "created_at": now, "updated_at": now}
    await reservations.set(reservation_id, HazelcastJsonValue(json.dumps(entry)))
    assert await seats.replace_if_same(f"{showtime_id}:1-1", "A", reservation_id)
    assert await seats.replace_if_same(f"{showtime_id}:1-2", "A", reservation_id)

    await asyncio.sleep(0.4)
    await replica_a.expire_due_reservations.execute()

    final = await settled_entry(reservations, reservation_id)
    assert final["status"] == "expired" and final["settled"] is True and final["version"] == 2
    assert [await seats.get(f"{showtime_id}:1-{c}") for c in (1, 2, 3)] == ["A", "A", "A"]


async def test_crash_between_state_cas_and_seat_effects_is_repaired(raw, replica_a, settings):
    showtime_id = await open_showtime(raw)
    reservations = await raw.get_map(settings.reservations_map)
    seats = await raw.get_map("seats")
    reservation_id = str(uuid.uuid7())
    now = int(time.time() * 1000)
    old = now - settings.settle_grace_ms - 1
    entry = {"id": reservation_id, "showtime_id": showtime_id, "user_id": "alice", "seats": [[2, 1], [2, 2]], "amount": 2000,
             "status": "sold", "expires_at": now + 10_000, "settled": False, "payments": [{"ref": "p", "result": "paid", "reason": None, "recorded_at": old}],
             "version": 3, "created_at": old, "updated_at": old}
    await reservations.set(reservation_id, HazelcastJsonValue(json.dumps(entry)))
    await seats.put(f"{showtime_id}:2-1", reservation_id)
    await seats.put(f"{showtime_id}:2-2", reservation_id)

    await replica_a.repair_unsettled_reservations.execute()

    assert (await settled_entry(reservations, reservation_id))["settled"] is True
    assert [await seats.get(f"{showtime_id}:2-{c}") for c in (1, 2)] == ["S", "S"]
