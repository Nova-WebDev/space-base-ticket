import asyncio
import json
import time
import uuid

import pytest
from hazelcast.asyncio import HazelcastClient
from hazelcast.core import HazelcastJsonValue

from app.settings import Settings
from di.container import build_container
from payment.core.entities.reservation import ReservationStatus
from payment.core.errors.errors import PaymentTooLate


@pytest.fixture
def settings() -> Settings:
    return Settings()


@pytest.fixture
async def raw(settings):
    client = await HazelcastClient.create_and_start(cluster_name=settings.hz_cluster_name, cluster_members=settings.hz_member_list, default_int_type="LONG")
    yield client
    await client.shutdown()


@pytest.fixture
async def container(settings):
    async with build_container(settings) as built:
        yield built


async def _held(raw, settings, expires_in_ms: int = 60_000) -> tuple[str, str]:
    showtime_id = str(uuid.uuid7())
    reservation_id = str(uuid.uuid7())
    now = int(time.time() * 1000)
    entry = {"id": reservation_id, "showtime_id": showtime_id, "user_id": "alice", "seats": [[1, 1], [1, 2]], "amount": 2000, "status": "held",
             "expires_at": now + expires_in_ms, "settled": False, "payments": [], "version": 1, "created_at": now, "updated_at": now}
    await (await raw.get_map(settings.reservations_map)).set(reservation_id, HazelcastJsonValue(json.dumps(entry)))
    await (await raw.get_map("seats")).put_all({f"{showtime_id}:1-1": reservation_id, f"{showtime_id}:1-2": reservation_id})
    return showtime_id, reservation_id


async def test_ten_truly_concurrent_starts_extend_once(raw, container, settings):
    _, reservation_id = await _held(raw, settings)
    original = (await (await raw.get_map(settings.reservations_map)).get(reservation_id)).loads()["expires_at"]
    results = await asyncio.gather(*(container.start_payment.execute(reservation_id, "alice") for _ in range(10)))
    assert {result.expires_at for result in results} == {original + settings.payment_extension_seconds * 1000}
    stored = (await (await raw.get_map(settings.reservations_map)).get(reservation_id)).loads()
    assert stored["status"] == "paying" and stored["version"] == 2


async def test_purchase_sells_seats_on_the_real_cluster(raw, container, settings):
    showtime_id, reservation_id = await _held(raw, settings)
    await container.start_payment.execute(reservation_id, "alice")
    sold = await container.complete_payment.execute(reservation_id, "alice", "pay-it")
    assert sold.status is ReservationStatus.SOLD
    seats = await raw.get_map("seats")
    assert [await seats.get(f"{showtime_id}:1-{c}") for c in (1, 2)] == ["S", "S"]
    stored = (await (await raw.get_map(settings.reservations_map)).get(reservation_id)).loads()
    assert stored["settled"] is True and [(p["ref"], p["result"], p["reason"]) for p in stored["payments"]] == [("pay-it", "paid", None)]


async def test_late_completion_refunds_on_the_real_cluster(raw, container, settings):
    showtime_id, reservation_id = await _held(raw, settings, expires_in_ms=50)
    await asyncio.sleep(0.1)
    reservations = await raw.get_map(settings.reservations_map)
    entry = (await reservations.get(reservation_id))
    paying = {**entry.loads(), "status": "paying", "version": 2}
    assert await reservations.replace_if_same(reservation_id, entry, HazelcastJsonValue(json.dumps(paying)))
    with pytest.raises(PaymentTooLate):
        await container.complete_payment.execute(reservation_id, "alice", "pay-late")
    seats = await raw.get_map("seats")
    assert [await seats.get(f"{showtime_id}:1-{c}") for c in (1, 2)] == ["A", "A"]
    stored = (await reservations.get(reservation_id)).loads()
    assert stored["status"] == "expired" and [p["result"] for p in stored["payments"]] == ["refunded"]


async def test_outbox_items_land_in_the_configured_ringbuffer(raw, container, settings):
    _, reservation_id = await _held(raw, settings)
    ringbuffer = await raw.get_ringbuffer(settings.persistence_ringbuffer)
    before = await ringbuffer.tail_sequence()
    await container.start_payment.execute(reservation_id, "alice")

    async def landed():
        while await ringbuffer.tail_sequence() == before:
            await asyncio.sleep(0.02)

    await asyncio.wait_for(landed(), timeout=3)
    item = json.loads(await ringbuffer.read_one(await ringbuffer.tail_sequence()))
    assert item["type"] == "reservation.payment_started" and item["reservation"]["id"] == reservation_id
