import asyncio
import time
import uuid

import redis.asyncio as redis

from support.api import get_reservation, open_showtime, reserve, seat_state, user, wait_until
from support.docker import run_script
from support.payments import complete, start
from support.postgres import drained
from support.settings import REDIS_URL
from support.sse import SseListener

CHAOS = "/scripts/chaos-kill-member.sh"
SALES_DURING_OUTAGE = 10
SSE_RECOVERY_SECONDS = 45


async def _redis_up() -> bool:
    client = redis.from_url(REDIS_URL, socket_connect_timeout=1, socket_timeout=1)
    try:
        return bool(await client.ping())
    except Exception:
        return False
    finally:
        await client.aclose()


async def test_redis_outage_keeps_selling_and_paying_and_drops_sse_events(http, hz, pg):
    showtime_id = await open_showtime(http, rows=4, cols=5)
    buyer = user()
    listener = await SseListener(buyer).start()
    try:
        code, output = await run_script(CHAOS, "kill", "redis")
        assert code == 0, output
        assert not await _redis_up()
        statuses, sold, slowest = [], [], 0.0
        for index in range(SALES_DURING_OUTAGE):
            seat = (1 + index // 5, 1 + index % 5)
            began = time.monotonic()
            created = await reserve(http, showtime_id, buyer, [seat])
            reservation_id = created.json().get("reservation_id")
            started = await start(http, reservation_id, buyer)
            paid = await complete(http, reservation_id, buyer, f"outage-{uuid.uuid4().hex[:12]}")
            slowest = max(slowest, time.monotonic() - began)
            statuses.extend([created.status_code, started.status_code, paid.status_code])
            sold.append(reservation_id)
        print(f"[redis-outage] {SALES_DURING_OUTAGE} purchases, statuses {sorted(set(statuses))}, slowest purchase {slowest:.3f}s")
        assert statuses == [202, 200, 200] * SALES_DURING_OUTAGE
        assert slowest < 2.0
        for reservation_id in sold:
            assert (await get_reservation(http, reservation_id, buyer)).json()["status"] == "sold"
        seat_map = (await http.get(f"/api/tickets/showtimes/{showtime_id}/seats")).json()
        assert seat_state(seat_map, 1, 1) == "sold" and seat_state(seat_map, 2, 5) == "sold"
        await asyncio.sleep(1)
        assert [event for event in listener.events if event.payload.get("data", {}).get("reservation_id") in sold] == []
        assert listener.matching("seats.held", showtime_id=showtime_id) == []
    finally:
        code, output = await run_script(CHAOS, "start", "redis")
        assert code == 0, output
        assert await wait_until(_redis_up, timeout=30, interval=0.5)

    try:
        async def sse_is_back():
            probe = await reserve(http, showtime_id, buyer, [(4, 5)]) if not listener.matching("seats.held", showtime_id=showtime_id) else None
            if probe is not None and probe.status_code == 202:
                await http.delete(f"/api/tickets/reservations/{probe.json()['reservation_id']}", headers={"X-User-Id": buyer})
            return bool(listener.matching("seats.held", showtime_id=showtime_id))

        assert await wait_until(sse_is_back, timeout=SSE_RECOVERY_SECONDS, interval=1.0)
    finally:
        await listener.stop()
    assert await drained(pg, hz)
    assert await pg.fetchval("SELECT count(*) FROM reservations WHERE id = ANY($1::uuid[]) AND status = 'sold'", sold) == SALES_DURING_OUTAGE
