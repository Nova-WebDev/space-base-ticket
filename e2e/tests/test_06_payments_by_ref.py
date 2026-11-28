import asyncio
import uuid

from support.api import get_reservation, open_showtime, reserve, seat_state, user
from support.payments import complete, start
from support.postgres import drained
from support.settings import HOLD_SECONDS, PAYMENT_EXTENSION_SECONDS
from support.sse import SseListener

NOT_ACTIVE_REASON = "reservation was not active when payment arrived"
ALREADY_PAID_REASON = "reservation was already paid with another payment"


def _ref(label: str) -> str:
    return f"{label}-{uuid.uuid4().hex[:12]}"


async def _rows(pg, reservation_id: str) -> list[tuple]:
    return [tuple(row) for row in await pg.fetch("SELECT payment_ref, result, reason FROM payments WHERE reservation_id = $1 ORDER BY created_at, payment_ref", reservation_id)]


async def test_complete_without_start_sells_the_held_reservation(http, hz, pg):
    showtime_id = await open_showtime(http, rows=2, cols=2)
    owner = user()
    reservation_id = (await reserve(http, showtime_id, owner, [(1, 1)])).json()["reservation_id"]
    ref = _ref("direct")
    paid = await complete(http, reservation_id, owner, ref)
    assert paid.status_code == 200, paid.text
    assert paid.json() == {"reservation_id": reservation_id, "status": "paid", "payment_ref": ref}
    response = await http.get(f"/api/tickets/showtimes/{showtime_id}/seats")
    assert response.status_code == 200, (response.status_code, response.text, response.headers.get("x-instance"))
    assert seat_state(response.json(), 1, 1) == "sold"
    assert await drained(pg, hz)
    assert await _rows(pg, reservation_id) == [(ref, "paid", None)]


async def test_a_second_ref_after_a_refund_gets_its_own_refund_and_event(http, hz, pg):
    showtime_id = await open_showtime(http, rows=2, cols=2)
    owner = user()
    listener = await SseListener(owner).start()
    try:
        reservation_id = (await reserve(http, showtime_id, owner, [(2, 2)])).json()["reservation_id"]
        assert (await start(http, reservation_id, owner)).status_code == 200
        await asyncio.sleep(HOLD_SECONDS + PAYMENT_EXTENSION_SECONDS + 0.3)
        first, second = _ref("late-1"), _ref("late-2")
        too_late = await complete(http, reservation_id, owner, first)
        assert too_late.status_code == 409 and too_late.json()["code"] == "PAYMENT_TOO_LATE"
        again = await complete(http, reservation_id, owner, second)
        assert again.status_code == 409 and again.json()["code"] == "PAYMENT_TOO_LATE"
        assert again.json()["details"]["payment_ref"] == second
        assert again.json()["details"]["refund"]["reason"] == NOT_ACTIVE_REASON
        for ref in (first, second):
            failed = await listener.wait_for("reservation.payment_failed", timeout=5, payment_ref=ref)
            assert failed.payload["data"]["reservation_id"] == reservation_id
        assert (await complete(http, reservation_id, owner, second)).json() == again.json()
        refs = [(p["ref"], p["result"]) for p in (await get_reservation(http, reservation_id, owner)).json()["payments"]]
        assert refs == [(first, "refunded"), (second, "refunded")]
    finally:
        await listener.stop()
    assert await drained(pg, hz)
    rows = await _rows(pg, reservation_id)
    assert [(ref, result) for ref, result, _ in rows] == [(first, "refunded"), (second, "refunded")]
    assert rows[1][2] == NOT_ACTIVE_REASON


async def test_a_different_ref_after_a_sale_is_already_paid_and_refunded(http, hz, pg):
    showtime_id = await open_showtime(http, rows=2, cols=2)
    owner = user()
    reservation_id = (await reserve(http, showtime_id, owner, [(1, 2)])).json()["reservation_id"]
    paid_ref, extra_ref = _ref("paid"), _ref("extra")
    assert (await complete(http, reservation_id, owner, paid_ref)).status_code == 200
    extra = await complete(http, reservation_id, owner, extra_ref)
    assert extra.status_code == 409
    assert extra.json()["code"] == "ALREADY_PAID"
    assert extra.json()["details"]["refund"]["reason"] == ALREADY_PAID_REASON
    assert await drained(pg, hz)
    assert await _rows(pg, reservation_id) == [(paid_ref, "paid", None), (extra_ref, "refunded", ALREADY_PAID_REASON)]
