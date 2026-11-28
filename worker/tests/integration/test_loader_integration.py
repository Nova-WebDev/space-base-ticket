import asyncio
import json
import time
import uuid
from datetime import UTC, datetime, timedelta

import asyncpg
from hazelcast.core import HazelcastJsonValue

from app.db import create_engine
from showtime.core.use_cases.load_due_showtimes import LoadDueShowtimes
from showtime.infrastructure.data.showtime_repository import LOADER_LOCK_KEY, PostgresShowtimeRepository
from showtime.infrastructure.hazelcast.keys import seat_keys
from showtime.infrastructure.hazelcast.showtime_space import HazelcastShowtimeSpace
from app.kernel.clock import SystemClock

EXPECTED_TABLES = {"showtimes", "reservations", "sold_seats", "payments", "consumer_offsets", "invariant_violations", "alembic_version"}


def _iso(moment: datetime) -> str:
    return moment.isoformat()


async def _wait_until(predicate, timeout: float):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = await predicate()
        if result:
            return result
        await asyncio.sleep(0.05)
    return None


async def test_migrations_create_every_table(pg):
    rows = await pg.fetch("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
    assert {row["table_name"] for row in rows} == EXPECTED_TABLES


async def test_payments_are_keyed_by_payment_ref(pg):
    key = await pg.fetch(
        "SELECT k.column_name FROM information_schema.table_constraints c JOIN information_schema.key_column_usage k "
        "ON c.constraint_name = k.constraint_name WHERE c.table_name = 'payments' AND c.constraint_type = 'PRIMARY KEY'"
    )
    assert [row["column_name"] for row in key] == ["payment_ref"]
    assert await pg.fetchval("SELECT version_num FROM alembic_version") == "0002"


async def test_sale_opens_automatically_when_its_time_passes(api, hz):
    opens_at = datetime.now(UTC) + timedelta(seconds=2)
    created = await api.post("/api/admin/showtimes", json={"title": "Dune", "hall": "H1", "rows": 10, "cols": 12, "price": 1500000, "sale_opens_at": _iso(opens_at)})
    assert created.status_code == 201
    showtime_id = created.json()["id"]
    showtimes = await hz.get_map("showtimes")
    seats = await hz.get_map("seats")

    await asyncio.sleep(max(0.0, (opens_at - datetime.now(UTC)).total_seconds() - 0.5))
    assert await showtimes.get(showtime_id) is None
    assert await seats.get(f"{showtime_id}:1-1") is None

    async def is_open():
        value = await showtimes.get(showtime_id)
        return value is not None and value.loads()["status"] == "open"

    assert await _wait_until(is_open, timeout=5)
    opened_at = (await showtimes.get(showtime_id)).loads()["opened_at"]
    assert opened_at >= int(opens_at.timestamp() * 1000)

    values = await seats.get_all(seat_keys(showtime_id, 10, 12))
    assert len(values) == 120
    assert set(values.values()) == {"A"}

    async def pg_open():
        return (await api.get(f"/api/admin/showtimes/{showtime_id}")).json()["status"] == "open"

    assert await _wait_until(pg_open, timeout=3)
    detail = (await api.get(f"/api/admin/showtimes/{showtime_id}")).json()
    assert detail["hazelcast_status"] == "open"

    patched = await api.patch(f"/api/admin/showtimes/{showtime_id}", json={"sale_opens_at": _iso(datetime.now(UTC) + timedelta(days=1))})
    assert patched.status_code == 409
    assert patched.json()["code"] == "SHOWTIME_ALREADY_LOADING"


async def test_rescheduled_sale_does_not_open_at_the_old_time(api, hz):
    opens_at = datetime.now(UTC) + timedelta(seconds=1)
    created = (await api.post("/api/admin/showtimes", json={"title": "T", "hall": "H", "rows": 2, "cols": 2, "price": 10, "sale_opens_at": _iso(opens_at)})).json()
    moved = await api.patch(f"/api/admin/showtimes/{created['id']}", json={"sale_opens_at": _iso(opens_at + timedelta(hours=1))})
    assert moved.status_code == 200
    await asyncio.sleep(2)
    assert await (await hz.get_map("showtimes")).get(created["id"]) is None
    assert (await api.get(f"/api/admin/showtimes/{created['id']}")).json()["status"] == "scheduled"


async def _insert_showtime(pg, status: str, rows: int = 3, cols: int = 3) -> str:
    showtime_id = str(uuid.uuid7())
    now = datetime.now(UTC)
    await pg.execute(
        "INSERT INTO showtimes (id, title, hall, rows, cols, price, sale_opens_at, status, created_at, updated_at) VALUES ($1, 'T', 'H', $2, $3, 100, $4, $5, $4, $4)",
        showtime_id, rows, cols, now - timedelta(seconds=1), status,
    )
    return showtime_id


def _entry(showtime_id: str, status: str, rows: int = 3, cols: int = 3) -> HazelcastJsonValue:
    return HazelcastJsonValue(json.dumps({"id": showtime_id, "title": "T", "hall": "H", "rows": rows, "cols": cols, "price": 100, "status": status, "opened_at": None}))


async def _loader(settings, hz) -> tuple[LoadDueShowtimes, object]:
    engine = create_engine(settings.database_url)
    space = HazelcastShowtimeSpace(await hz.get_map("showtimes"), await hz.get_map("seats"))
    return LoadDueShowtimes(PostgresShowtimeRepository(engine), space, SystemClock()), engine


async def test_loader_finishes_a_load_interrupted_after_partial_seats(settings, hz, pg):
    showtime_id = await _insert_showtime(pg, "loading")
    showtimes = await hz.get_map("showtimes")
    seats = await hz.get_map("seats")
    await showtimes.put(showtime_id, _entry(showtime_id, "loading"))
    await seats.put_all({key: "A" for key in seat_keys(showtime_id, 3, 3)[:4]})
    loader, engine = await _loader(settings, hz)
    try:
        report = await loader.execute()
    finally:
        await engine.dispose()
    assert showtime_id in report.opened
    assert (await showtimes.get(showtime_id)).loads()["status"] == "open"
    assert set((await seats.get_all(seat_keys(showtime_id, 3, 3))).values()) == {"A"}
    assert len(await seats.get_all(seat_keys(showtime_id, 3, 3))) == 9
    assert await pg.fetchval("SELECT status FROM showtimes WHERE id = $1", showtime_id) == "open"


async def test_open_in_hazelcast_only_fixes_postgres_and_keeps_holds(settings, hz, pg):
    showtime_id = await _insert_showtime(pg, "loading")
    showtimes = await hz.get_map("showtimes")
    seats = await hz.get_map("seats")
    await showtimes.put(showtime_id, _entry(showtime_id, "open"))
    await seats.put_all({key: "A" for key in seat_keys(showtime_id, 3, 3)})
    await seats.put(f"{showtime_id}:2-2", "some-reservation")
    loader, engine = await _loader(settings, hz)
    try:
        report = await loader.execute()
    finally:
        await engine.dispose()
    assert showtime_id in report.repaired
    assert await seats.get(f"{showtime_id}:2-2") == "some-reservation"
    assert await pg.fetchval("SELECT status FROM showtimes WHERE id = $1", showtime_id) == "open"


async def test_second_loader_is_excluded_by_the_advisory_lock(settings, hz, pg):
    showtime_id = await _insert_showtime(pg, "scheduled")
    holder = await asyncpg.connect(settings.database_url.replace("+asyncpg", ""))
    try:
        assert await holder.fetchval("SELECT pg_try_advisory_lock($1)", LOADER_LOCK_KEY)
        loader, engine = await _loader(settings, hz)
        try:
            report = await loader.execute()
        finally:
            await engine.dispose()
        assert report.lock_acquired is False
        assert await (await hz.get_map("showtimes")).get(showtime_id) is None
    finally:
        await holder.close()
