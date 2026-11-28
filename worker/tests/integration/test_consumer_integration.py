import asyncio
import json
import time
import uuid
from datetime import UTC, datetime

from hazelcast.proxy.ringbuffer import OVERFLOW_POLICY_FAIL

from app.db import create_engine
from persistence.core.entities.events import ReadBatch
from persistence.core.use_cases.consume_persistence_events import ConsumePersistenceEvents
from persistence.infrastructure.data.postgres_store import PostgresPersistenceStore
from persistence.infrastructure.hazelcast.ringbuffer_source import AsyncioSleeper, RingbufferEventSource
from tests.unit.consumer_fakes import item

PAID = {"ref": "pay-1", "result": "paid", "reason": None, "recorded_at": 1_764_230_500_000}
REFUND = {"ref": "pay-2", "result": "refunded", "reason": "reservation was already paid with another payment", "recorded_at": 1_764_230_600_000}


async def _showtime(pg) -> str:
    showtime_id = str(uuid.uuid7())
    now = datetime.now(UTC)
    await pg.execute("INSERT INTO showtimes (id, title, hall, rows, cols, price, sale_opens_at, status, created_at, updated_at) VALUES ($1, 'T', 'H', 5, 5, 10, $2, 'open', $2, $2)", showtime_id, now)
    return showtime_id


async def _consumer(settings, hz=None, source=None) -> tuple[ConsumePersistenceEvents, object]:
    engine = create_engine(settings.database_url)
    if source is None:
        source = RingbufferEventSource(await hz.get_ringbuffer(settings.persistence_ringbuffer))
    subject = ConsumePersistenceEvents(source, PostgresPersistenceStore(engine), AsyncioSleeper(), settings.consumer_name, settings.persist_batch_max)
    await subject.load()
    return subject, engine


async def test_version_guard_duplicates_and_payments_on_postgres(settings, pg):
    showtime_id = await _showtime(pg)
    rid = str(uuid.uuid7())
    subject, engine = await _consumer(settings, source=object())
    try:
        batch = [item(rid, 1, "held", showtime=showtime_id), item(rid, 3, "sold", seats=((1, 1), (1, 2)), payments=(PAID,), showtime=showtime_id),
                 item(rid, 2, "paying", showtime=showtime_id), item(rid, 3, "sold", seats=((1, 1), (1, 2)), payments=(PAID,), showtime=showtime_id),
                 item(rid, 4, "sold", seats=((1, 1), (1, 2)), payments=(PAID, REFUND), showtime=showtime_id)]
        await subject.apply(ReadBatch(list(enumerate(batch))))
    finally:
        await engine.dispose()
    row = await pg.fetchrow("SELECT status, version, seats FROM reservations WHERE id = $1", rid)
    assert (row["status"], row["version"]) == ("sold", 4)
    assert json.loads(row["seats"]) == [[1, 1], [1, 2]]
    assert await pg.fetchval("SELECT count(*) FROM sold_seats WHERE reservation_id = $1", rid) == 2
    payments = [tuple(r) for r in await pg.fetch("SELECT payment_ref, result, reason FROM payments WHERE reservation_id = $1 ORDER BY payment_ref", rid)]
    assert payments == [("pay-1", "paid", None), ("pay-2", "refunded", REFUND["reason"])]
    assert await pg.fetchval("SELECT last_sequence FROM consumer_offsets WHERE name = $1", settings.consumer_name) == 4
    assert await pg.fetchval("SELECT count(*) FROM invariant_violations") == 0


async def test_double_sale_is_recorded_in_the_same_transaction_and_the_batch_continues(settings, pg):
    showtime_id = await _showtime(pg)
    first, second, third = (str(uuid.uuid7()) for _ in range(3))
    subject, engine = await _consumer(settings, source=object())
    try:
        report = await subject.apply(ReadBatch(list(enumerate([
            item(first, 3, "sold", showtime=showtime_id), item(second, 3, "sold", showtime=showtime_id), item(third, 1, "held", seats=((2, 2),), showtime=showtime_id),
        ]))))
    finally:
        await engine.dispose()
    assert len(report.double_sales) == 1
    violation = await pg.fetchrow("SELECT kind, payload FROM invariant_violations")
    assert violation["kind"] == "double_sale"
    assert json.loads(violation["payload"])["sold_to"] == first and json.loads(violation["payload"])["also_sold_to"] == second
    assert await pg.fetchval("SELECT count(*) FROM reservations WHERE id = $1", third) == 1
    assert await pg.fetchval("SELECT last_sequence FROM consumer_offsets") == 2


async def test_event_for_an_unknown_showtime_is_recorded_not_retried_forever(settings, pg):
    good_showtime = await _showtime(pg)
    subject, engine = await _consumer(settings, source=object())
    try:
        await subject.apply(ReadBatch([(0, item("01a2aaaa-0000-7000-8000-000000000001", showtime=str(uuid.uuid7()))), (1, item(str(uuid.uuid7()), showtime=good_showtime))]))
    finally:
        await engine.dispose()
    assert await pg.fetchval("SELECT kind FROM invariant_violations") == "unapplicable_event"
    assert await pg.fetchval("SELECT count(*) FROM reservations") == 1
    assert await pg.fetchval("SELECT last_sequence FROM consumer_offsets") == 1


async def test_consumer_drains_the_ringbuffer_and_resumes_from_the_stored_offset(settings, pg, hz):
    showtime_id = await _showtime(pg)
    ringbuffer = await hz.get_ringbuffer(settings.persistence_ringbuffer)
    ids = [str(uuid.uuid7()) for _ in range(5)]
    for rid in ids[:3]:
        assert await ringbuffer.add(item(rid, 1, showtime=showtime_id), OVERFLOW_POLICY_FAIL) >= 0

    subject, engine = await _consumer(settings, hz)
    task = asyncio.create_task(subject.run_forever())
    try:
        async def drained(count):
            while await pg.fetchval("SELECT count(*) FROM reservations") < count:
                await asyncio.sleep(0.05)
        await asyncio.wait_for(drained(3), timeout=5)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await engine.dispose()
    assert await pg.fetchval("SELECT last_sequence FROM consumer_offsets") == 2

    for rid in ids[3:]:
        await ringbuffer.add(item(rid, 1, showtime=showtime_id), OVERFLOW_POLICY_FAIL)
    restarted, engine = await _consumer(settings, hz)
    assert restarted.last_sequence == 2
    task = asyncio.create_task(restarted.run_forever())
    try:
        await asyncio.wait_for(drained(5), timeout=5)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await engine.dispose()
    assert await pg.fetchval("SELECT last_sequence FROM consumer_offsets") == 4
    assert await pg.fetchval("SELECT count(*) FROM invariant_violations") == 0


async def test_container_runs_the_consumer_in_its_lifespan(settings, pg, hz, container):
    showtime_id = await _showtime(pg)
    rid = str(uuid.uuid7())
    await (await hz.get_ringbuffer(settings.persistence_ringbuffer)).add(item(rid, 1, showtime=showtime_id), OVERFLOW_POLICY_FAIL)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not await pg.fetchval("SELECT count(*) FROM reservations WHERE id = $1", rid):
        await asyncio.sleep(0.05)
    assert await pg.fetchval("SELECT status FROM reservations WHERE id = $1", rid) == "held"


async def test_offset_reset_after_sequence_regression_on_postgres(settings, pg):
    showtime_id = await _showtime(pg)
    subject, engine = await _consumer(settings, source=object())
    try:
        await subject.apply(ReadBatch([(40, item(str(uuid.uuid7()), showtime=showtime_id))]))
        await subject.apply(ReadBatch([(0, item(str(uuid.uuid7()), showtime=showtime_id))]))
    finally:
        await engine.dispose()
    assert await pg.fetchval("SELECT last_sequence FROM consumer_offsets") == 0
    assert await pg.fetchval("SELECT count(*) FROM reservations") == 2
