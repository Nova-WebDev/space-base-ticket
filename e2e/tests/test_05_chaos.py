import asyncio
import json
import random

from support.api import open_showtime, reserve, user, wait_until
from support.docker import run_script
from support.postgres import drained
from support.settings import HOLD_SECONDS
from support.space import check_consistency, seat_values, snapshot

CHAOS = "/scripts/chaos-kill-member.sh"


async def _cluster_size(hz) -> int:
    return len(hz.cluster_service.get_members())


async def test_11_member_loss_during_overlapping_reservations_keeps_every_invariant(http, hz, pg):
    showtime_id = await open_showtime(http, rows=10, cols=10)
    rng = random.Random(11)
    requests = [rng.sample([(r, c) for r in range(1, 11) for c in range(1, 11)], rng.randint(1, 6)) for _ in range(300)]

    async def paced(seats, index):
        await asyncio.sleep(index * 0.004)
        return await reserve(http, showtime_id, user(), seats)

    async def kill_soon():
        await asyncio.sleep(0.3)
        return await run_script(CHAOS, "kill", "hz2")

    killed = asyncio.create_task(kill_soon())
    try:
        responses = await asyncio.gather(*(paced(seats, i) for i, seats in enumerate(requests)))
        code, output = await killed
        assert code == 0, output
        codes = [response.status_code for response in responses]
        assert set(codes) <= {202, 409, 500}, {c: codes.count(c) for c in set(codes)}
        assert codes.count(202) > 0
        winners = {response.json()["reservation_id"] for response in responses if response.status_code == 202}

        snap = await snapshot(hz, showtime_id, 10, 10)
        assert check_consistency(snap) == []
        assert winners <= set(snap.second)

        async def all_released():
            return set((await seat_values(hz, showtime_id, 10, 10)).values()) == {"A"}

        assert await wait_until(all_released, timeout=HOLD_SECONDS + 15), await seat_values(hz, showtime_id, 10, 10)
        final = await snapshot(hz, showtime_id, 10, 10)
        assert check_consistency(final) == []
        assert {json.loads(final.second[rid])["status"] for rid in winners} == {"expired"}
        assert await drained(pg, hz, timeout=30)
        rows = {str(row["id"]): (row["status"], row["version"]) for row in await pg.fetch("SELECT id, status, version FROM reservations WHERE showtime_id = $1", showtime_id)}
        space = {rid: json.loads(raw) for rid, raw in final.second.items()}
        assert {rid: (e["status"], e["version"]) for rid, e in space.items()} == {rid: rows.get(rid) for rid in space}
    finally:
        code, output = await run_script(CHAOS, "start", "hz2")
        assert code == 0, output

        async def three_members():
            return await _cluster_size(hz) == 3

        assert await wait_until(three_members, timeout=90, interval=0.5)
