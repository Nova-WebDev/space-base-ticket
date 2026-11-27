import httpx
import pytest

from app.main import create_app


@pytest.fixture
async def api(world):
    application = create_app()
    application.state.container = world.container
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=application), base_url="http://test") as client:
        yield client


async def test_start_and_complete_shapes(api, world):
    world.place()
    started = await api.post("/api/payments/reservations/r-1/start", headers={"X-User-Id": "alice"})
    assert started.status_code == 200
    assert started.json() == {"reservation_id": "r-1", "status": "paying", "amount": 2000, "expires_at": "2025-11-27T08:08:00.000Z"}
    completed = await api.post("/api/payments/reservations/r-1/complete", json={"payment_ref": "pay-1"}, headers={"X-User-Id": "alice"})
    assert completed.status_code == 200
    assert completed.json() == {"reservation_id": "r-1", "status": "paid", "payment_ref": "pay-1"}


async def test_too_late_body_carries_the_refund(api, world):
    world.place()
    await api.post("/api/payments/reservations/r-1/start", headers={"X-User-Id": "alice"})
    world.clock.advance(10_000_000)
    response = await api.post("/api/payments/reservations/r-1/complete", json={"payment_ref": "pay-1"}, headers={"X-User-Id": "alice"})
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "PAYMENT_TOO_LATE"
    assert body["details"]["refund"] == {"amount": 2000, "reason": "hold expired before payment completed"}


@pytest.mark.parametrize("path", ["/api/payments/reservations/r-1/start", "/api/payments/reservations/r-1/complete"])
async def test_user_is_required(api, world, path):
    world.place()
    response = await api.post(path, json={"payment_ref": "p"})
    assert response.status_code == 401
    assert response.json()["code"] == "USER_REQUIRED"


@pytest.mark.parametrize("body", [{}, {"payment_ref": 5}, {"payment_ref": "p", "amount": 1}])
async def test_bad_complete_body_is_400(api, world, body):
    world.place()
    response = await api.post("/api/payments/reservations/r-1/complete", json=body, headers={"X-User-Id": "alice"})
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_PAYMENT_REQUEST"


async def test_unknown_reservation_is_404(api):
    response = await api.post("/api/payments/reservations/nope/start", headers={"X-User-Id": "alice"})
    assert response.status_code == 404
    assert response.json()["code"] == "RESERVATION_NOT_FOUND"
