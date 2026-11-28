import httpx
import pytest

from app.main import create_app
from reservation.core.entities.reservation import ReservationStatus


@pytest.fixture
async def api(world):
    application = create_app()
    application.state.container = world.container
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=application), base_url="http://test") as client:
        yield client


async def test_seat_map_shape(api, world):
    world.open_showtime(rows=1, cols=2)
    response = await api.get("/api/tickets/showtimes/show-1/seats")
    assert response.status_code == 200
    assert response.json() == {"showtime_id": "show-1", "title": "Dune", "hall": "Hall 1", "rows": 1, "cols": 2, "price": 1000,
                               "seats": [{"row": 1, "col": 1, "state": "available"}, {"row": 1, "col": 2, "state": "available"}]}


async def test_reserve_returns_202_pending_before_any_side_effect(api, world):
    world.open_showtime()
    response = await api.post("/api/tickets/showtimes/show-1/reservations", json={"seats": [{"row": 2, "col": 2}, {"row": 1, "col": 3}]}, headers={"X-User-Id": "alice"})
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "pending"
    assert body["seats"] == [{"row": 1, "col": 3}, {"row": 2, "col": 2}]
    assert body["amount"] == 2000
    assert body["expires_at"].endswith("Z")
    assert world.outbox.events == [] and world.publisher.types() == ["seats.held"]
    assert len(world.runner.queued) == 1


@pytest.mark.parametrize(
    ("method", "path"),
    [("post", "/api/tickets/showtimes/show-1/reservations"), ("get", "/api/tickets/reservations/r1"), ("delete", "/api/tickets/reservations/r1")],
)
@pytest.mark.parametrize("header", [None, "", "   "])
async def test_user_routes_require_a_user(api, world, method, path, header):
    world.open_showtime()
    headers = {} if header is None else {"X-User-Id": header}
    kwargs = {"json": {"seats": [{"row": 1, "col": 1}]}} if method == "post" else {}
    response = await getattr(api, method)(path, headers=headers, **kwargs)
    assert response.status_code == 401
    assert response.json()["code"] == "USER_REQUIRED"


@pytest.mark.parametrize(
    "body",
    [{}, {"seats": "A1"}, {"seats": [{"row": "1", "col": 1}]}, {"seats": [{"row": 1}]}, {"seats": [{"row": 1, "col": 1, "x": 1}]}, {"seats": [], "extra": 1}],
)
async def test_malformed_reserve_body_is_400_invalid_seats(api, world, body):
    world.open_showtime()
    response = await api.post("/api/tickets/showtimes/show-1/reservations", json=body, headers={"X-User-Id": "alice"})
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_SEATS"


async def test_conflict_body_names_the_seat(api, world):
    world.open_showtime()
    await world.reserve([(1, 1)], user="bob")
    response = await api.post("/api/tickets/showtimes/show-1/reservations", json={"seats": [{"row": 1, "col": 1}]}, headers={"X-User-Id": "alice"})
    assert response.status_code == 409
    assert response.json() == {"code": "SEATS_UNAVAILABLE", "message": "seat is not available", "details": {"seat": {"row": 1, "col": 1}, "reason": "taken"}}


async def test_get_and_cancel_flow(api, world):
    world.open_showtime()
    reservation = await world.reserve([(1, 1)])
    read = await api.get(f"/api/tickets/reservations/{reservation.id}", headers={"X-User-Id": "alice"})
    assert read.status_code == 200
    assert read.json()["status"] == "held" and read.json()["payments"] == []
    assert (await api.get(f"/api/tickets/reservations/{reservation.id}", headers={"X-User-Id": "bob"})).status_code == 404
    cancelled = await api.delete(f"/api/tickets/reservations/{reservation.id}", headers={"X-User-Id": "alice"})
    assert cancelled.status_code == 200
    assert cancelled.json() == {"reservation_id": reservation.id, "status": "cancelled"}
    again = await api.delete(f"/api/tickets/reservations/{reservation.id}", headers={"X-User-Id": "alice"})
    assert again.status_code == 409 and again.json()["code"] == "RESERVATION_NOT_CANCELLABLE"
    assert world.status(reservation.id) is ReservationStatus.CANCELLED


async def test_unknown_showtime_and_reservation_are_404(api):
    assert (await api.get("/api/tickets/showtimes/nope/seats")).json()["code"] == "SHOWTIME_NOT_FOUND"
    response = await api.get("/api/tickets/reservations/nope", headers={"X-User-Id": "alice"})
    assert response.status_code == 404 and response.json()["code"] == "RESERVATION_NOT_FOUND"
