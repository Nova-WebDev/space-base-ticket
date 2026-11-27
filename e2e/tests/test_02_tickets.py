import asyncio
import json
import random
import time

import httpx
from hazelcast.core import HazelcastJsonValue

from support.postgres import drained
from support.api import create_showtime, get_reservation, open_showtime, reserve, seat_state, user, wait_open, wait_until
from support.settings import BASE_URL, HOLD_SECONDS
from support.space import check_consistency, seat_values, snapshot
from support.sse import SseListener

EXPIRY_WAIT_S = HOLD_SECONDS + 3


async def test_01_single_seat_contention_has_exactly_one_winner(http):
    showtime_id = await open_showtime(http, rows=5, cols=5)
    responses = await asyncio.gather(*(reserve(http, showtime_id, user(), [(3, 3)]) for _ in range(500)))
    codes = [response.status_code for response in responses]
    assert codes.count(202) == 1, {code: codes.count(code) for code in set(codes)}
    assert codes.count(409) == 499
    assert {response.json()["code"] for response in responses if response.status_code == 409} == {"SEATS_UNAVAILABLE"}


async def test_02_overlapping_multi_seat_requests_never_double_book(http, hz, pg):
    showtime_id = await open_showtime(http, rows=10, cols=10)
    rng = random.Random(20261127)
    requests = [rng.sample([(r, c) for r in range(1, 11) for c in range(1, 11)], rng.randint(1, 6)) for _ in range(300)]
    responses = await asyncio.gather(*(reserve(http, showtime_id, user(), seats) for seats in requests))
    winners = [response.json() for response in responses if response.status_code == 202]
    assert {response.status_code for response in responses} <= {202, 409}
    assert winners

    snap = await snapshot(hz, showtime_id, 10, 10)
    assert check_consistency(snap) == []
    assert {winner["reservation_id"] for winner in winners} <= set(snap.second)

    async def all_released():
        values = await seat_values(hz, showtime_id, 10, 10)
        return set(values.values()) == {"A"}

    assert await wait_until(all_released, timeout=EXPIRY_WAIT_S)
    final = await snapshot(hz, showtime_id, 10, 10)
    assert check_consistency(final) == []
    statuses = {json.loads(final.second[winner["reservation_id"]])["status"] for winner in winners}
    assert statuses == {"expired"}

    assert await drained(pg, hz)
    space = {rid: json.loads(raw) for rid, raw in final.second.items()}
    rows = {str(row["id"]): row for row in await pg.fetch("SELECT id, status, version, seats FROM reservations WHERE showtime_id = $1", showtime_id)}
    assert set(rows) == set(space)
    for rid, entry in space.items():
        assert (rows[rid]["status"], rows[rid]["version"]) == (entry["status"], entry["version"]), rid
        assert json.loads(rows[rid]["seats"]) == entry["seats"]
    assert await pg.fetchval("SELECT count(*) FROM sold_seats WHERE showtime_id = $1", showtime_id) == 0


async def test_03_expired_hold_releases_the_seat_and_notifies(http, hz, pg):
    showtime_id = await open_showtime(http, rows=3, cols=3)
    alice = user()
    listener = await SseListener(alice).start()
    try:
        created = await reserve(http, showtime_id, alice, [(2, 2)])
        assert created.status_code == 202
        reservation_id = created.json()["reservation_id"]
        released = await listener.wait_for("seats.released", timeout=EXPIRY_WAIT_S, showtime_id=showtime_id)
        assert released.payload["data"]["reason"] == "expired"
        assert released.payload["data"]["seats"] == [{"row": 2, "col": 2}]
        seat_map = (await http.get(f"/api/tickets/showtimes/{showtime_id}/seats")).json()
        assert seat_state(seat_map, 2, 2) == "available"
        reservation = (await get_reservation(http, reservation_id, alice)).json()
        assert reservation["status"] == "expired"
        await listener.wait_for("reservation.expired", timeout=2, reservation_id=reservation_id)
        assert await drained(pg, hz)
        assert await pg.fetchval("SELECT status FROM reservations WHERE id = $1", reservation_id) == "expired"
    finally:
        await listener.stop()


async def test_07_sold_seat_is_final(http, hz):
    showtime_id = await open_showtime(http, rows=2, cols=2)
    await (await hz.get_map("seats")).put(f"{showtime_id}:1-1", "S")
    response = await reserve(http, showtime_id, user(), [(1, 1)])
    assert response.status_code == 409
    assert response.json()["code"] == "SEATS_UNAVAILABLE"
    assert await (await hz.get_map("seats")).get(f"{showtime_id}:1-1") == "S"


async def test_08_sale_opens_automatically_at_its_time(http, hz):
    showtime_id = await create_showtime(http, rows=2, cols=2, opens_in_s=2)
    early = await reserve(http, showtime_id, user(), [(1, 1)])
    assert early.status_code == 404
    assert early.json()["code"] == "SHOWTIME_NOT_FOUND"
    await wait_open(http, showtime_id, timeout=6)
    late = await reserve(http, showtime_id, user(), [(1, 1)])
    assert late.status_code == 202


async def test_08_loading_showtime_is_sale_not_open(http, hz):
    showtime_id = await create_showtime(http, rows=2, cols=2, opens_in_s=3600)
    entry = {"id": showtime_id, "title": "E2E", "hall": "Hall E", "rows": 2, "cols": 2, "price": 1000, "status": "loading", "opened_at": None}
    await (await hz.get_map("showtimes")).put(showtime_id, HazelcastJsonValue(json.dumps(entry)))
    for _ in range(3):
        response = await reserve(http, showtime_id, user(), [(1, 1)])
        assert response.status_code == 409
        assert response.json()["code"] == "SALE_NOT_OPEN"
        seat_map = await http.get(f"/api/tickets/showtimes/{showtime_id}/seats")
        assert seat_map.status_code == 409 and seat_map.json()["code"] == "SALE_NOT_OPEN"


async def test_09_sse_audiences_for_hold_confirm_and_expiry(http):
    showtime_id = await open_showtime(http, rows=3, cols=3)
    alice, bob = user(), user()
    alice_events = await SseListener(alice).start()
    bob_events = await SseListener(bob).start()
    try:
        created = await reserve(http, showtime_id, alice, [(1, 1), (1, 2)])
        assert created.status_code == 202
        reservation_id = created.json()["reservation_id"]

        for listener in (alice_events, bob_events):
            held = await listener.wait_for("seats.held", timeout=5, showtime_id=showtime_id)
            assert held.payload["data"]["seats"] == [{"row": 1, "col": 1}, {"row": 1, "col": 2}]
            assert held.payload["meta"]["version"] == 1
            assert set(held.payload["meta"]) == {"event_id", "type", "occurred_at", "version"}

        confirmed = await alice_events.wait_for("reservation.confirmed", timeout=5, reservation_id=reservation_id)
        assert confirmed.payload["data"]["amount"] == 2000
        assert confirmed.payload["data"]["expires_at"] == created.json()["expires_at"]

        for listener in (alice_events, bob_events):
            released = await listener.wait_for("seats.released", timeout=EXPIRY_WAIT_S, showtime_id=showtime_id)
            assert released.payload["data"]["reason"] == "expired"
        expired = await alice_events.wait_for("reservation.expired", timeout=3, reservation_id=reservation_id)
        assert expired.payload["meta"]["version"] == 2

        await asyncio.sleep(0.5)
        assert [event for event in bob_events.events if event.name.startswith("reservation.")] == []
    finally:
        await alice_events.stop()
        await bob_events.stop()


async def test_hold_on_one_replica_is_visible_on_every_replica_within_one_second(http):
    showtime_id = await open_showtime(http, rows=4, cols=4)
    for _ in range(6):
        await http.get(f"/api/tickets/showtimes/{showtime_id}/seats")
    created = await reserve(http, showtime_id, user(), [(4, 4)])
    assert created.status_code == 202
    reserved_by = created.headers["x-instance"]
    started = time.perf_counter()
    seen_held: set[str] = set()
    instances: set[str] = set()
    async with httpx.AsyncClient(base_url=BASE_URL) as client:
        while time.perf_counter() - started < 1.0 and (len(instances) < 3 or seen_held != instances):
            response = await client.get(f"/api/tickets/showtimes/{showtime_id}/seats")
            instances.add(response.headers["x-instance"])
            if seat_state(response.json(), 4, 4) == "held":
                seen_held.add(response.headers["x-instance"])
    assert len(instances) == 3
    assert seen_held == instances, f"reserved on {reserved_by}; held seen on {seen_held} of {instances} within 1 s"
