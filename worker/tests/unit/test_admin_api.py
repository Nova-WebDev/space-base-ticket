import httpx
import pytest

from app.main import create_app
from di.container import build_use_cases
from showtime.core.use_cases.load_due_showtimes import LoadDueShowtimes

VALID = {"title": "Dune", "hall": "Hall 1", "rows": 10, "cols": 12, "price": 1500000, "sale_opens_at": "2026-12-01T18:00:00+03:30"}


@pytest.fixture
async def api(repository, space, clock, ids):
    application = create_app()
    application.state.container = build_use_cases(repository, space, clock, ids)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=application), base_url="http://test") as client:
        yield client


async def test_create_returns_201_with_utc_timestamps(api):
    response = await api.post("/api/admin/showtimes", json=VALID)
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "scheduled"
    assert body["sale_opens_at"] == "2026-12-01T14:30:00.000Z"
    assert set(body) == {"id", "title", "hall", "rows", "cols", "price", "sale_opens_at", "status", "created_at", "updated_at"}


@pytest.mark.parametrize(
    "change",
    [
        {"rows": 0},
        {"cols": 51},
        {"price": 0},
        {"rows": "10"},
        {"price": 1.5},
        {"sale_opens_at": "2026-12-01T18:00:00"},
        {"sale_opens_at": "tomorrow"},
        {"title": ""},
        {"unexpected": 1},
    ],
)
async def test_create_invalid_body_is_400_invalid_showtime(api, change):
    response = await api.post("/api/admin/showtimes", json={**VALID, **change})
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "INVALID_SHOWTIME"
    assert set(body) == {"code", "message", "details"}


async def test_create_missing_field_is_400_invalid_showtime(api):
    body = {key: value for key, value in VALID.items() if key != "price"}
    response = await api.post("/api/admin/showtimes", json=body)
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_SHOWTIME"


async def test_create_non_json_body_is_400_invalid_showtime(api):
    response = await api.post("/api/admin/showtimes", content=b"not json", headers={"content-type": "application/json"})
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_SHOWTIME"


async def test_get_returns_postgres_and_hazelcast_status(api):
    created = (await api.post("/api/admin/showtimes", json=VALID)).json()
    response = await api.get(f"/api/admin/showtimes/{created['id']}")
    assert response.status_code == 200
    assert response.json()["status"] == "scheduled"
    assert response.json()["hazelcast_status"] is None


@pytest.mark.parametrize("showtime_id", ["0193a1c2-0000-7000-8000-000000000000", "nope"])
async def test_get_unknown_is_404(api, showtime_id):
    response = await api.get(f"/api/admin/showtimes/{showtime_id}")
    assert response.status_code == 404
    assert response.json()["code"] == "SHOWTIME_NOT_FOUND"


async def test_patch_reschedules(api):
    created = (await api.post("/api/admin/showtimes", json=VALID)).json()
    response = await api.patch(f"/api/admin/showtimes/{created['id']}", json={"sale_opens_at": "2026-12-02T10:00:00Z"})
    assert response.status_code == 200
    assert response.json()["sale_opens_at"] == "2026-12-02T10:00:00.000Z"


async def test_patch_after_loading_is_409(api, repository, space, clock):
    created = (await api.post("/api/admin/showtimes", json={**VALID, "sale_opens_at": "2020-01-01T00:00:00Z"})).json()
    await LoadDueShowtimes(repository, space, clock).execute()
    response = await api.patch(f"/api/admin/showtimes/{created['id']}", json={"sale_opens_at": "2026-12-02T10:00:00Z"})
    assert response.status_code == 409
    assert response.json()["code"] == "SHOWTIME_ALREADY_LOADING"


async def test_patch_unknown_is_404(api):
    response = await api.patch("/api/admin/showtimes/0193a1c2-0000-7000-8000-000000000000", json={"sale_opens_at": "2026-12-02T10:00:00Z"})
    assert response.status_code == 404


async def test_patch_naive_timestamp_is_400(api):
    created = (await api.post("/api/admin/showtimes", json=VALID)).json()
    response = await api.patch(f"/api/admin/showtimes/{created['id']}", json={"sale_opens_at": "2026-12-02T10:00:00"})
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_SHOWTIME"


async def test_unknown_route_is_404_with_error_body(api):
    response = await api.get("/api/admin/nothing")
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"
