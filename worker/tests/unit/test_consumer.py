import asyncio
import logging

import pytest

from persistence.core.entities.events import ReadBatch
from persistence.core.use_cases.consume_persistence_events import ConsumePersistenceEvents
from tests.unit.consumer_fakes import FakeSleeper, FakeSource, FakeStore, item

PAID = {"ref": "p1", "result": "paid", "reason": None, "recorded_at": 1_764_230_500_000}
REFUND_P2 = {"ref": "p2", "result": "refunded", "reason": "reservation was already paid with another payment", "recorded_at": 1_764_230_600_000}


def consumer(source, store, sleeper=None, batch_max=500) -> ConsumePersistenceEvents:
    return ConsumePersistenceEvents(source, store, sleeper or FakeSleeper(), "persistence-events", batch_max)


async def _drain(subject: ConsumePersistenceEvents) -> None:
    with pytest.raises(asyncio.CancelledError):
        await subject.run_forever()


async def test_out_of_order_events_keep_the_highest_version():
    store = FakeStore()
    await _drain(consumer(FakeSource([item(version=1), item(version=3, status="sold"), item(version=2, status="paying")]), store))
    assert store.reservations["r1"] == {"status": "sold", "version": 3}
    assert store.offsets["persistence-events"] == 2


async def test_duplicate_events_are_idempotent():
    store = FakeStore()
    sold = item(version=3, status="sold", payments=(PAID,))
    await _drain(consumer(FakeSource([sold, sold, sold]), store))
    assert store.reservations["r1"]["version"] == 3
    assert store.sold == {("s1", 1, 1): "r1"}
    assert store.payments == {"p1": ("r1", "paid", None)}
    assert store.violations == []


async def test_double_sale_is_recorded_and_consumption_continues(caplog):
    store = FakeStore()
    items = [item("r1", 3, "sold"), item("r2", 3, "sold"), item("r3", 1)]
    with caplog.at_level(logging.CRITICAL, logger="worker"):
        await _drain(consumer(FakeSource(items), store))
    assert [kind for kind, _ in store.violations] == ["double_sale"]
    assert store.violations[0][1]["sold_to"] == "r1" and store.violations[0][1]["also_sold_to"] == "r2"
    assert any("DOUBLE SALE" in record.message for record in caplog.records)
    assert "r3" in store.reservations
    assert store.offsets["persistence-events"] == 2


async def test_gap_is_logged_and_consumption_continues_from_the_head(caplog):
    store = FakeStore()
    store.offsets["persistence-events"] = 4
    subject = consumer(FakeSource([item(f"r{i}") for i in range(12)], head=10), store)
    with caplog.at_level(logging.ERROR, logger="worker"):
        await _drain(subject)
    assert subject.gaps == [5]
    assert any("5 persistence events expired unread" in record.message for record in caplog.records)
    assert store.offsets["persistence-events"] == 11
    assert set(store.reservations) == {"r10", "r11"}


async def test_failed_batch_is_retried_with_backoff_without_advancing():
    store = FakeStore()
    store.failures_left = 6
    observed = []
    subject = None

    def record_offset():
        observed.append((subject.last_sequence, store.offsets.get("persistence-events")))

    sleeper = FakeSleeper(record_offset)
    subject = consumer(FakeSource([item("r1"), item("r2")]), store, sleeper)
    await _drain(subject)
    assert sleeper.delays == [1, 2, 4, 8, 16, 30]
    assert observed == [(-1, None)] * 6
    assert store.apply_calls == 7
    assert store.offsets["persistence-events"] == 1


async def test_restart_resumes_after_the_stored_offset():
    store = FakeStore()
    store.offsets["persistence-events"] = 1
    source = FakeSource([item("r0"), item("r1"), item("r2"), item("r3")])
    await _drain(consumer(source, store))
    assert source.reads[0] == 2
    assert set(store.reservations) == {"r2", "r3"}


async def test_batches_respect_the_maximum_size():
    store = FakeStore()
    source = FakeSource([item(f"r{i}") for i in range(7)])
    await _drain(consumer(source, store, batch_max=3))
    assert source.reads == [0, 3, 6, 7]
    assert store.apply_calls == 3


async def test_malformed_items_are_recorded_and_skipped():
    store = FakeStore()
    await _drain(consumer(FakeSource(["not json", '{"type": "reservation.created"}', item("ok")]), store))
    assert [kind for kind, _ in store.violations] == ["malformed_event", "malformed_event"]
    assert "ok" in store.reservations
    assert store.offsets["persistence-events"] == 2


async def test_conflicting_payment_results_are_a_violation():
    store = FakeStore()
    refunded = {"ref": "p1", "result": "refunded", "reason": "late", "recorded_at": 1_764_230_600_000}
    await _drain(consumer(FakeSource([item(version=3, status="sold", payments=(PAID,)), item(version=4, status="expired", payments=(refunded,))]), store))
    assert [kind for kind, _ in store.violations] == ["payment_conflict"]


async def test_every_payment_ref_of_a_reservation_is_recorded_once():
    store = FakeStore()
    sold = item(version=3, status="sold", payments=(PAID,))
    refunded_second = item(version=4, status="sold", payments=(PAID, REFUND_P2))
    await _drain(consumer(FakeSource([sold, refunded_second, refunded_second]), store))
    assert store.payments == {"p1": ("r1", "paid", None), "p2": ("r1", "refunded", REFUND_P2["reason"])}
    assert store.violations == []


async def test_the_same_payment_ref_on_two_reservations_is_a_violation():
    store = FakeStore()
    await _drain(consumer(FakeSource([item("r1", 3, "sold", payments=(PAID,)), item("r2", 3, "sold", seats=((2, 2),), payments=(PAID,))]), store))
    assert [kind for kind, _ in store.violations] == ["payment_conflict"]
    assert store.payments["p1"][0] == "r1"


async def test_apply_reports_double_sales_to_the_caller():
    store = FakeStore()
    subject = consumer(FakeSource([]), store)
    await subject.load()
    report = await subject.apply(ReadBatch([(0, item("a", 3, "sold")), (1, item("b", 3, "sold"))]))
    assert len(report.double_sales) == 1
    assert subject.last_sequence == 1


async def test_sequence_regression_after_cluster_loss_is_critical_and_resets_the_offset(caplog):
    store = FakeStore()
    store.offsets["persistence-events"] = 500
    subject = consumer(FakeSource([]), store)
    await subject.load()
    with caplog.at_level(logging.CRITICAL, logger="worker"):
        await subject.apply(ReadBatch([(0, item("fresh")), (1, item("fresh2"))]))
    assert subject.regressions == [(501, 0)]
    assert any("went backwards" in record.message for record in caplog.records)
    assert store.offsets["persistence-events"] == 1
    assert subject.last_sequence == 1
