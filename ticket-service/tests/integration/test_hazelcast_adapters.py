import json
import time
import uuid

from reservation.core.entities.events import PersistenceEvent, PersistenceEventType
from reservation.core.entities.reservation import Reservation, ReservationStatus
from reservation.core.entities.seat import Seat
from reservation.infrastructure.hazelcast.persistence_outbox import RingbufferPersistenceOutbox
from reservation.infrastructure.hazelcast.reservation_repository import HazelcastReservationRepository
from reservation.infrastructure.hazelcast.seat_repository import HazelcastSeatRepository
from tests.integration.conftest import open_showtime


def _reservation(status=ReservationStatus.HELD, expires_in=60_000, settled=False, updated_ago=0, now: int | None = None) -> Reservation:
    now = int(time.time() * 1000) if now is None else now
    return Reservation(str(uuid.uuid7()), "s", "u", (Seat(1, 1),), 10, status, now + expires_in, settled, (), 1, now, now - updated_ago)


async def test_seat_cas_semantics_on_real_cluster(raw):
    showtime_id = await open_showtime(raw)
    seats = HazelcastSeatRepository(await raw.get_map("seats"), near_cache_enabled=False)
    seat = Seat(2, 3)
    assert await seats.acquire(showtime_id, seat, "r1") is True
    assert await seats.acquire(showtime_id, seat, "r2") is False
    assert await seats.release(showtime_id, seat, "r2") is False
    assert await seats.sell(showtime_id, seat, "r1") is True
    assert await seats.release(showtime_id, seat, "r1") is False
    assert await seats.acquire(showtime_id, seat, "r3") is False
    assert await (await raw.get_map("seats")).get(f"{showtime_id}:2-3") == "S"
    assert await seats.acquire(showtime_id, Seat(99, 99), "r1") is False
    assert await (await raw.get_map("seats")).get(f"{showtime_id}:99-99") is None


async def test_reservation_cas_uses_the_exact_stored_value(raw, settings):
    repository = HazelcastReservationRepository(await raw.get_map(settings.reservations_map))
    created = await repository.create(_reservation())
    read = await repository.get(created.reservation.id)
    assert read.reservation == created.reservation
    paying = await repository.replace(read, read.reservation.transition(ReservationStatus.PAYING, read.reservation.updated_at + 1))
    assert paying is not None and paying.reservation.version == 2
    assert await repository.replace(read, read.reservation.transition(ReservationStatus.CANCELLED, 0)) is None
    settled = await repository.replace(paying, paying.reservation.transition(ReservationStatus.SOLD, 5).settle())
    assert (await repository.get(created.reservation.id)).reservation == settled.reservation
    assert await repository.remove(paying) is False
    assert await repository.remove(settled) is True
    assert await repository.get(created.reservation.id) is None


async def test_reaper_predicates_on_real_cluster(raw):
    repository = HazelcastReservationRepository(await raw.get_map(f"reservations-it-{uuid.uuid4().hex[:8]}"))
    now = int(time.time() * 1000)
    due = await repository.create(_reservation(expires_in=-1, now=now))
    paying_due = await repository.create(_reservation(status=ReservationStatus.PAYING, expires_in=-1, now=now))
    future = await repository.create(_reservation(expires_in=60_000, now=now))
    unsettled_old = await repository.create(_reservation(status=ReservationStatus.SOLD, updated_ago=10_000, now=now))
    unsettled_new = await repository.create(_reservation(status=ReservationStatus.EXPIRED, updated_ago=0, now=now))
    retained = await repository.create(_reservation(status=ReservationStatus.CANCELLED, settled=True, updated_ago=4_000_000, now=now))
    ours = {s.reservation.id for s in (due, paying_due, future, unsettled_old, unsettled_new, retained)}

    def mine(found):
        return {s.reservation.id for s in found} & ours

    assert mine(await repository.find_due(now)) == {due.reservation.id, paying_due.reservation.id}
    assert mine(await repository.find_unsettled(now - 5000)) == {unsettled_old.reservation.id}
    assert mine(await repository.find_retained(now - 3_600_000)) == {retained.reservation.id}
    for stored in await repository.find_due(now):
        if stored.reservation.id in ours:
            assert await repository.remove(stored) is True


async def test_outbox_writes_json_items_to_the_configured_ringbuffer(raw):
    name = f"persistence-events-it-{uuid.uuid4().hex[:8]}"
    ringbuffer = await raw.get_ringbuffer(name)
    assert await ringbuffer.capacity() == 440000
    reservation = _reservation()
    await RingbufferPersistenceOutbox(ringbuffer).add(PersistenceEvent("e-1", PersistenceEventType.CREATED, reservation, 123))
    result = await ringbuffer.read_many(0, 1, 10)
    item = json.loads(result[0])
    assert item["type"] == "reservation.created" and item["reservation"]["id"] == reservation.id and item["occurred_at"] == 123


async def test_ownership_check_is_a_no_op_cas_on_the_real_cluster(raw):
    showtime_id = await open_showtime(raw)
    seats = HazelcastSeatRepository(await raw.get_map("seats"), near_cache_enabled=False)
    seat = Seat(1, 4)
    assert await seats.owns(showtime_id, seat, "r1") is False
    assert await seats.acquire(showtime_id, seat, "r1") is True
    assert await seats.owns(showtime_id, seat, "r1") is True
    assert await seats.owns(showtime_id, seat, "r2") is False
    assert await (await raw.get_map("seats")).get(f"{showtime_id}:1-4") == "r1"


async def test_find_written_matches_only_the_exact_stored_bytes(raw, settings):
    repository = HazelcastReservationRepository(await raw.get_map(settings.reservations_map))
    created = await repository.create(_reservation())
    paying = created.reservation.transition(ReservationStatus.PAYING, created.reservation.updated_at + 1)
    assert await repository.find_written(paying) is None
    assert await repository.replace(created, paying) is not None
    found = await repository.find_written(paying)
    assert found is not None and found.reservation == paying
    assert await repository.find_written(paying.settle()) is None
    assert await repository.replace(found, paying.settle()) is not None
