import uuid
import asyncio

from support import docker
from support.api import open_showtime, reserve, user, wait_until
from support.payments import complete, start
from support.postgres import drained

RUN = uuid.uuid4().hex[:8]


async def test_10_worker_restart_catches_up_from_the_stored_offset(http, hz, pg):
    showtime_id = await open_showtime(http, rows=3, cols=3)
    assert await drained(pg, hz)
    offset_before = await pg.fetchval("SELECT last_sequence FROM consumer_offsets WHERE name = 'persistence-events'")

    await docker.stop("worker")
    try:
        sold = []
        for col in (1, 2, 3):
            owner = user()
            created = await reserve(http, showtime_id, owner, [(1, col)])
            assert created.status_code == 202
            rid = created.json()["reservation_id"]
            assert (await start(http, rid, owner)).status_code == 200
            assert (await complete(http, rid, owner, f"pay-{col}-{RUN}")).status_code == 200
            sold.append(rid)
        await asyncio.sleep(1)
        assert await pg.fetchval("SELECT count(*) FROM reservations WHERE id = ANY($1::uuid[])", sold) == 0
        tail_while_down = await (await hz.get_ringbuffer("persistence-events")).tail_sequence()
        assert tail_while_down > offset_before
    finally:
        await docker.start("worker")

    async def worker_healthy():
        return (await http.get("/api/admin/showtimes/00000000-0000-7000-8000-000000000000")).status_code == 404

    assert await wait_until(worker_healthy, timeout=60, interval=0.5)
    assert await drained(pg, hz, timeout=30)
    rows = await pg.fetch("SELECT id, status, version FROM reservations WHERE id = ANY($1::uuid[])", sold)
    assert sorted((row["status"], row["version"]) for row in rows) == [("sold", 3)] * 3
    assert await pg.fetchval("SELECT count(*) FROM sold_seats WHERE showtime_id = $1", showtime_id) == 3
    assert await pg.fetchval("SELECT count(*) FROM payments WHERE reservation_id = ANY($1::uuid[]) AND result = 'paid'", sold) == 3
    assert await pg.fetchval("SELECT last_sequence FROM consumer_offsets WHERE name = 'persistence-events'") >= tail_while_down
