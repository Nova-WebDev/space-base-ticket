import uuid
import asyncio
import time
from datetime import datetime

from support.postgres import drained
from support.api import get_reservation, open_showtime, reserve, seat_state, user, wait_until
from support.payments import complete, start
from support.settings import HOLD_SECONDS, PAYMENT_EXTENSION_SECONDS
from support.space import check_consistency, snapshot
from support.sse import SseListener

RUN = uuid.uuid4().hex[:8]

FULL_WINDOW_S = HOLD_SECONDS + PAYMENT_EXTENSION_SECONDS


def _ms(iso: str) -> int:
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)


async def _held(http, rows=3, cols=3, seats=((1, 1),)):
    showtime_id = await open_showtime(http, rows=rows, cols=cols)
    owner = user()
    created = await reserve(http, showtime_id, owner, list(seats))
    assert created.status_code == 202
    return showtime_id, owner, created.json()


async def test_04_concurrent_starts_extend_exactly_once(http):
    _, owner, created = await _held(http)
    responses = await asyncio.gather(*(start(http, created["reservation_id"], owner) for _ in range(10)))
    assert [response.status_code for response in responses] == [200] * 10
    deadlines = {response.json()["expires_at"] for response in responses}
    assert len(deadlines) == 1
    assert _ms(deadlines.pop()) == _ms(created["expires_at"]) + PAYMENT_EXTENSION_SECONDS * 1000
    assert {response.json()["status"] for response in responses} == {"paying"}


async def test_05_late_payment_is_refunded_and_releases_seats(http, hz, pg):
    showtime_id, owner, created = await _held(http, seats=((2, 2), (2, 3)))
    reservation_id = created["reservation_id"]
    assert (await start(http, reservation_id, owner)).status_code == 200
    await asyncio.sleep(FULL_WINDOW_S + 0.3)
    late = await complete(http, reservation_id, owner, f"pay-late-{RUN}")
    assert late.status_code == 409
    body = late.json()
    assert body["code"] == "PAYMENT_TOO_LATE"
    assert body["details"]["refund"]["amount"] == created["amount"]
    assert body["details"]["refund"]["reason"] in {"hold expired before payment completed", "reservation was not active when payment arrived"}
    seat_map = (await http.get(f"/api/tickets/showtimes/{showtime_id}/seats")).json()
    assert seat_state(seat_map, 2, 2) == "available" and seat_state(seat_map, 2, 3) == "available"
    reservation = (await get_reservation(http, reservation_id, owner)).json()
    assert reservation["status"] == "expired"
    assert [(p["ref"], p["result"]) for p in reservation["payments"]] == [(f"pay-late-{RUN}", "refunded")]
    again = await complete(http, reservation_id, owner, f"pay-late-{RUN}")
    assert again.status_code == 409 and again.json() == body
    assert await drained(pg, hz)
    payment = await pg.fetchrow("SELECT payment_ref, result, amount FROM payments WHERE reservation_id = $1", reservation_id)
    assert tuple(payment) == (f"pay-late-{RUN}", "refunded", created["amount"])
    assert await pg.fetchval("SELECT status FROM reservations WHERE id = $1", reservation_id) == "expired"


async def test_06_deadline_race_ends_sold_or_refunded_never_both(http, hz, pg):
    rows, cols = 20, 10
    showtime_id = await open_showtime(http, rows=rows, cols=cols)
    owners = [user() for _ in range(rows * cols)]
    seats = [(r, c) for r in range(1, rows + 1) for c in range(1, cols + 1)]
    created = await asyncio.gather(*(reserve(http, showtime_id, owner, [seat]) for owner, seat in zip(owners, seats)))
    assert all(response.status_code == 202 for response in created)
    ids = [response.json()["reservation_id"] for response in created]
    started = await asyncio.gather(*(start(http, rid, owner) for rid, owner in zip(ids, owners)))
    assert all(response.status_code == 200 for response in started)
    deadlines = [_ms(response.json()["expires_at"]) for response in started]

    async def complete_near_deadline(index: int):
        offset_ms = (index % 21) * 5 - 50
        delay = (deadlines[index] + offset_ms) / 1000 - time.time()
        if delay > 0:
            await asyncio.sleep(delay)
        return await complete(http, ids[index], owners[index], f"pay-{index}-{RUN}")

    results = await asyncio.gather(*(complete_near_deadline(i) for i in range(len(ids))))
    codes = [response.status_code for response in results]
    assert set(codes) <= {200, 409}
    assert {response.json()["code"] for response in results if response.status_code == 409} <= {"PAYMENT_TOO_LATE"}

    reservations = await hz.get_map("reservations")
    seat_map = await hz.get_map("seats")
    for index, response in enumerate(results):
        entry = (await reservations.get(ids[index])).loads()

        async def settled(rid=ids[index]):
            return (await reservations.get(rid)).loads()["settled"]

        assert await wait_until(settled, timeout=5)
        entry = (await reservations.get(ids[index])).loads()
        value = await seat_map.get(f"{showtime_id}:{seats[index][0]}-{seats[index][1]}")
        if response.status_code == 200:
            assert entry["status"] == "sold" and [(p["ref"], p["result"], p["reason"]) for p in entry["payments"]] == [(f"pay-{index}-{RUN}", "paid", None)]
            assert value == "S"
        else:
            assert entry["status"] == "expired" and [(p["ref"], p["result"]) for p in entry["payments"]] == [(f"pay-{index}-{RUN}", "refunded")]
            assert value == "A"
    assert check_consistency(await snapshot(hz, showtime_id, rows, cols)) == []
    assert 0 < codes.count(200) < len(codes), f"race window missed: {codes.count(200)} sold of {len(codes)}"
    assert await drained(pg, hz)
    sold_rows = await pg.fetchval("SELECT count(*) FROM sold_seats WHERE showtime_id = $1", showtime_id)
    assert sold_rows == codes.count(200)
    results_by_kind = dict(await pg.fetch("SELECT p.result, count(*) FROM payments p JOIN reservations r ON r.id = p.reservation_id WHERE r.showtime_id = $1 GROUP BY p.result", showtime_id))
    assert results_by_kind.get("paid", 0) == codes.count(200)
    assert results_by_kind.get("refunded", 0) == codes.count(409)


async def test_07_sold_seat_is_final_after_a_real_purchase(http, hz):
    showtime_id, owner, created = await _held(http, seats=((3, 3),))
    reservation_id = created["reservation_id"]
    assert (await start(http, reservation_id, owner)).status_code == 200
    paid = await complete(http, reservation_id, owner, f"pay-final-{RUN}")
    assert paid.status_code == 200
    assert paid.json() == {"reservation_id": reservation_id, "status": "paid", "payment_ref": f"pay-final-{RUN}"}
    retry = await reserve(http, showtime_id, user(), [(3, 3)])
    assert retry.status_code == 409 and retry.json()["code"] == "SEATS_UNAVAILABLE"
    assert await (await hz.get_map("seats")).get(f"{showtime_id}:3-3") == "S"
    await asyncio.sleep(HOLD_SECONDS + PAYMENT_EXTENSION_SECONDS + 1)
    assert await (await hz.get_map("seats")).get(f"{showtime_id}:3-3") == "S"
    assert (await get_reservation(http, reservation_id, owner)).json()["status"] == "sold"


async def test_09_sse_audiences_for_payment_events(http):
    showtime_id = await open_showtime(http, rows=3, cols=3)
    alice, bob = user(), user()
    alice_events = await SseListener(alice).start()
    bob_events = await SseListener(bob).start()
    try:
        paid_res = (await reserve(http, showtime_id, alice, [(1, 1)])).json()["reservation_id"]
        late_res = (await reserve(http, showtime_id, alice, [(2, 2)])).json()["reservation_id"]
        started = await start(http, paid_res, alice)
        await start(http, late_res, alice)
        payment_started = await alice_events.wait_for("reservation.payment_started", timeout=5, reservation_id=paid_res)
        assert payment_started.payload["data"]["expires_at"] == started.json()["expires_at"]
        assert payment_started.payload["meta"]["version"] == 2

        assert (await complete(http, paid_res, alice, f"sse-ok-{RUN}")).status_code == 200
        paid = await alice_events.wait_for("reservation.paid", timeout=5, reservation_id=paid_res)
        assert paid.payload["data"]["payment_ref"] == f"sse-ok-{RUN}"
        for listener in (alice_events, bob_events):
            sold = await listener.wait_for("seats.sold", timeout=5, showtime_id=showtime_id)
            assert sold.payload["data"]["seats"] == [{"row": 1, "col": 1}]

        await asyncio.sleep(FULL_WINDOW_S + 0.3)
        assert (await complete(http, late_res, alice, f"sse-late-{RUN}")).status_code == 409
        failed = await alice_events.wait_for("reservation.payment_failed", timeout=5, reservation_id=late_res)
        assert failed.payload["data"]["payment_ref"] == f"sse-late-{RUN}"
        assert failed.payload["data"]["refund"]["amount"] == 1000

        await asyncio.sleep(0.5)
        assert [event for event in bob_events.events if event.name.startswith("reservation.")] == []
    finally:
        await alice_events.stop()
        await bob_events.stop()
