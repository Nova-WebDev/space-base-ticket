from dataclasses import replace

import pytest

from reservation.core.entities.reservation import ReservationStatus
from reservation.core.errors.errors import ReservationNotCancellable, ReservationNotFound


async def _reserved(world, seats=((1, 1), (1, 2))):
    world.open_showtime()
    reservation = await world.reserve(list(seats))
    await world.runner.run_all()
    world.outbox.events.clear()
    world.publisher.events.clear()
    return reservation


async def test_owner_reads_reservation(world):
    reservation = await _reserved(world)
    read = await world.container.get_reservation.execute(reservation.id, "alice")
    assert read.status is ReservationStatus.HELD


async def test_other_user_and_missing_reservation_are_404(world):
    reservation = await _reserved(world)
    with pytest.raises(ReservationNotFound):
        await world.container.get_reservation.execute(reservation.id, "mallory")
    with pytest.raises(ReservationNotFound):
        await world.container.get_reservation.execute("missing", "alice")


async def test_reading_a_due_hold_expires_it(world):
    reservation = await _reserved(world)
    world.clock.advance(300_000)
    read = await world.container.get_reservation.execute(reservation.id, "alice")
    assert read.status is ReservationStatus.EXPIRED
    assert read.version == 2
    assert world.reservations.current(reservation.id).settled is True
    assert set(world.held_by(reservation).values()) == {"A"}
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.expired"]
    assert sorted(world.publisher.types()) == ["reservation.expired", "seats.released"]
    assert world.publisher.of_type("seats.released")[0].data["reason"] == "expired"
    assert world.publisher.of_type("reservation.expired")[0].target == "alice"


async def test_cancel_releases_seats_and_settles(world):
    reservation = await _reserved(world)
    cancelled = await world.container.cancel_reservation.execute(reservation.id, "alice")
    assert cancelled.status is ReservationStatus.CANCELLED
    stored = world.reservations.current(reservation.id)
    assert stored.status is ReservationStatus.CANCELLED and stored.settled is True and stored.version == 2
    assert set(world.held_by(reservation).values()) == {"A"}
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.cancelled"]
    released = world.publisher.of_type("seats.released")[0]
    assert released.data == {"showtime_id": "show-1", "seats": [{"row": 1, "col": 1}, {"row": 1, "col": 2}], "reason": "cancelled"}
    assert released.target == "*" and released.version == 2


async def test_cancel_cas_applied_but_reported_lost_is_treated_as_won(world):
    reservation = await _reserved(world)
    world.reservations.report_lost_after_applying = 1
    cancelled = await world.container.cancel_reservation.execute(reservation.id, "alice")
    assert cancelled.status is ReservationStatus.CANCELLED
    assert world.reservations.current(reservation.id).settled is True
    assert set(world.held_by(reservation).values()) == {"A"}
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.cancelled"]
    assert len(world.publisher.of_type("seats.released")) == 1


async def test_cancel_by_other_user_is_404(world):
    reservation = await _reserved(world)
    with pytest.raises(ReservationNotFound):
        await world.container.cancel_reservation.execute(reservation.id, "mallory")
    assert world.status(reservation.id) is ReservationStatus.HELD


async def test_cancel_while_paying_is_409(world):
    reservation = await _reserved(world)
    stored = world.reservations.entries[reservation.id]
    world.reservations.put(stored.reservation.transition(ReservationStatus.PAYING, world.clock.now_ms()))
    with pytest.raises(ReservationNotCancellable) as raised:
        await world.container.cancel_reservation.execute(reservation.id, "alice")
    assert raised.value.details["status"] == "paying"
    assert set(world.held_by(reservation).values()) == {reservation.id}


async def test_cancel_twice_is_409(world):
    reservation = await _reserved(world)
    await world.container.cancel_reservation.execute(reservation.id, "alice")
    with pytest.raises(ReservationNotCancellable):
        await world.container.cancel_reservation.execute(reservation.id, "alice")


async def test_cancel_after_deadline_expires_instead(world):
    reservation = await _reserved(world)
    world.clock.advance(300_000)
    with pytest.raises(ReservationNotCancellable) as raised:
        await world.container.cancel_reservation.execute(reservation.id, "alice")
    assert raised.value.details["status"] == "expired"
    assert world.status(reservation.id) is ReservationStatus.EXPIRED


async def test_cancel_that_loses_a_cas_race_reevaluates(world):
    reservation = await _reserved(world)

    async def payment_starts_first(current, _new):
        world.reservations.put(current.reservation.transition(ReservationStatus.PAYING, world.clock.now_ms()))

    world.reservations.before_replace = payment_starts_first
    with pytest.raises(ReservationNotCancellable) as raised:
        await world.container.cancel_reservation.execute(reservation.id, "alice")
    assert raised.value.details["status"] == "paying"
    assert set(world.held_by(reservation).values()) == {reservation.id}
    assert world.runner.queued == []
