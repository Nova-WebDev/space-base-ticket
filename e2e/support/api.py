import asyncio
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx


def user() -> str:
    return f"user-{uuid.uuid4().hex[:12]}"


async def create_showtime(http: httpx.AsyncClient, rows: int = 10, cols: int = 10, price: int = 1000, opens_in_s: float = -1) -> str:
    opens_at = datetime.now(UTC) + timedelta(seconds=opens_in_s)
    response = await http.post("/api/admin/showtimes", json={"title": "E2E", "hall": "Hall E", "rows": rows, "cols": cols, "price": price, "sale_opens_at": opens_at.isoformat()})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def wait_open(http: httpx.AsyncClient, showtime_id: str, timeout: float = 10) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = await http.get(f"/api/tickets/showtimes/{showtime_id}/seats")
        if response.status_code == 200:
            return response.json()
        await asyncio.sleep(0.1)
    raise AssertionError(f"showtime {showtime_id} did not open within {timeout}s")


async def open_showtime(http: httpx.AsyncClient, rows: int = 10, cols: int = 10, price: int = 1000) -> str:
    showtime_id = await create_showtime(http, rows, cols, price)
    await wait_open(http, showtime_id)
    return showtime_id


async def reserve(http: httpx.AsyncClient, showtime_id: str, user_id: str, seats: list[tuple[int, int]]) -> httpx.Response:
    return await http.post(
        f"/api/tickets/showtimes/{showtime_id}/reservations",
        json={"seats": [{"row": r, "col": c} for r, c in seats]},
        headers={"X-User-Id": user_id},
    )


async def get_reservation(http: httpx.AsyncClient, reservation_id: str, user_id: str) -> httpx.Response:
    return await http.get(f"/api/tickets/reservations/{reservation_id}", headers={"X-User-Id": user_id})


def seat_state(seat_map: dict, row: int, col: int) -> str:
    return next(seat["state"] for seat in seat_map["seats"] if seat["row"] == row and seat["col"] == col)


async def wait_until(predicate, timeout: float, interval: float = 0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = await predicate()
        if result:
            return result
        await asyncio.sleep(interval)
    return None
