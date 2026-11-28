import asyncio
import json
import random
import time

from support.api import create_showtime, open_showtime, reserve, user, wait_until
from support.docker import run_script
from support.postgres import drained
from support.settings import HOLD_SECONDS, NEAR_CACHE_TTL_SECONDS
from support.space import check_consistency, seat_values, snapshot

CHAOS = "/scripts/chaos-kill-member.sh"


REPLICAS = 3
MEMBER_HEARTBEAT_TIMEOUT_SECONDS = 10
OPERATION_BACKUP_TIMEOUT_SECONDS = 2
FAILOVER_BOUND_SECONDS = MEMBER_HEARTBEAT_TIMEOUT_SECONDS + OPERATION_BACKUP_TIMEOUT_SECONDS + 1


async def _cluster_size(hz) -> int:
    return len(hz.cluster_service.get_members())


async def _seconds_until_every_replica_shows_all_available(http, showtime_id: str, limit: float) -> dict[str, float]:
    started = time.monotonic()
    fresh_since: dict[str, float] = {}
    stale_seen: dict[str, int] = {}
    while time.monotonic() - started < limit:
        response = await http.get(f"/api/tickets/showtimes/{showtime_id}/seats")
        instance = response.headers["x-instance"]
        if response.status_code == 200 and {seat["state"] for seat in response.json()["seats"]} == {"available"}:
            fresh_since.setdefault(instance, time.monotonic() - started)
        else:
            fresh_since.pop(instance, None)
            stale_seen[instance] = stale_seen.get(instance, 0) + 1
        if len(fresh_since) == REPLICAS:
            break
        await asyncio.sleep(0.05)
    print(f"[R-02] replica views fresh after (s): {fresh_since}; stale responses per replica: {stale_seen}")
    return fresh_since


async def test_11_member_loss_during_overlapping_reservations_keeps_every_invariant(http, hz, pg):
    showtime_id = await open_showtime(http, rows=10, cols=10)
    rng = random.Random(11)
    requests = [rng.sample([(r, c) for r in range(1, 11) for c in range(1, 11)], rng.randint(1, 6)) for _ in range(300)]

    async def paced(seats, index):
        await asyncio.sleep(index * 0.004)
        sent = time.monotonic()
        response = await reserve(http, showtime_id, user(), seats)
        return response, time.monotonic() - sent

    async def kill_soon():
        await asyncio.sleep(0.3)
        return await run_script(CHAOS, "kill", "hz2")

    killed = asyncio.create_task(kill_soon())
    try:
        timed = await asyncio.gather(*(paced(seats, i) for i, seats in enumerate(requests)))
        code, output = await killed
        assert code == 0, output
        responses = [response for response, _ in timed]
        durations = sorted(duration for _, duration in timed)
        codes = [response.status_code for response in responses]
        print(f"[chaos] codes {({c: codes.count(c) for c in set(codes)})}; max request {durations[-1]:.2f}s; p99 {durations[int(len(durations) * 0.99) - 1]:.2f}s")
        assert set(codes) <= {202, 409, 503}, {c: codes.count(c) for c in set(codes)}
        assert all(response.json()["code"] == "SPACE_UNAVAILABLE" for response in responses if response.status_code == 503)
        assert codes.count(202) > 0
        winners = {response.json()["reservation_id"] for response in responses if response.status_code == 202}

        snap = await snapshot(hz, showtime_id, 10, 10)
        problems = check_consistency(snap)
        assert problems == [], problems
        assert winners <= set(snap.second)

        async def all_released():
            return set((await seat_values(hz, showtime_id, 10, 10)).values()) == {"A"}

        assert await wait_until(all_released, timeout=HOLD_SECONDS + 15), await seat_values(hz, showtime_id, 10, 10)
        final = await snapshot(hz, showtime_id, 10, 10)
        problems = check_consistency(final)
        assert problems == [], problems
        assert {json.loads(final.second[rid])["status"] for rid in winners} == {"expired"}
        fresh = await _seconds_until_every_replica_shows_all_available(http, showtime_id, NEAR_CACHE_TTL_SECONDS + 5)
        assert len(fresh) == REPLICAS, fresh
        assert max(fresh.values()) <= NEAR_CACHE_TTL_SECONDS, fresh
        assert await drained(pg, hz, timeout=30)
        rows = {str(row["id"]): (row["status"], row["version"]) for row in await pg.fetch("SELECT id, status, version FROM reservations WHERE showtime_id = $1", showtime_id)}
        space = {rid: json.loads(raw) for rid, raw in final.second.items()}
        assert {rid: (e["status"], e["version"]) for rid, e in space.items()} == {rid: rows.get(rid) for rid in space}
        assert durations[-1] < FAILOVER_BOUND_SECONDS, durations[-5:]
    finally:
        code, output = await run_script(CHAOS, "start", "hz2")
        assert code == 0, output

        async def three_members():
            return await _cluster_size(hz) == 3

        assert await wait_until(three_members, timeout=90, interval=0.5)
    lags = await _new_showtime_visibility_after_rejoin(http, NEAR_CACHE_TTL_SECONDS + 5)
    print(f"[R-02 rejoin] slowest replica to serve a new showtime, per probe (s): {[round(lag, 2) for lag in lags]}")
    assert lags and max(lags) <= NEAR_CACHE_TTL_SECONDS, lags


async def _new_showtime_visibility_after_rejoin(http, window_s: float) -> list[float]:
    lags = []
    started = time.monotonic()
    while time.monotonic() - started < window_s:
        showtime_id = await create_showtime(http, rows=2, cols=2)
        first_ok, seen = None, {}
        probe_started = time.monotonic()
        while len(seen) < REPLICAS and time.monotonic() - probe_started < NEAR_CACHE_TTL_SECONDS + 5:
            response = await http.get(f"/api/tickets/showtimes/{showtime_id}/seats")
            if response.status_code == 200:
                first_ok = first_ok or time.monotonic()
                seen.setdefault(response.headers["x-instance"], time.monotonic())
            await asyncio.sleep(0.05)
        lags.append(max(seen.values()) - first_ok if len(seen) == REPLICAS else float("inf"))
        await asyncio.sleep(1)
    return lags

