from dataclasses import replace

from reservation.core.entities.reservation import Reservation, ReservationStatus
from reservation.core.entities.seat import Seat
import asyncio

from reservation.core.use_cases.cas import Writer
from reservation.core.use_cases.expire_due_reservations import ExpireDueReservations
from reservation.core.use_cases.transitions import Transitions
from tests.unit.fakes import FakeNonces


def _place(world, reservation_id: str, status: ReservationStatus, seats, *, expires_in: int = 300_000, settled: bool = False, updated_ago: int = 0, user: str = "alice") -> Reservation:
    now = world.clock.now_ms()
    reservation = Reservation(
        id=reservation_id, showtime_id="show-1", user_id=user, seats=tuple(Seat(r, c) for r, c in seats), amount=1000 * len(seats),
        status=status, expires_at=now + expires_in, settled=settled, payments=(), version=3, created_at=now - 10_000, updated_at=now - updated_ago,
    )
    world.reservations.put(reservation)
    return reservation


async def test_expire_releases_due_held_and_paying_holds(world):
    world.open_showtime()
    held = _place(world, "r-held", ReservationStatus.HELD, [(1, 1)], expires_in=0)
    paying = _place(world, "r-paying", ReservationStatus.PAYING, [(2, 1), (2, 2)], expires_in=-5)
    fresh = _place(world, "r-fresh", ReservationStatus.HELD, [(3, 1)], expires_in=1)
    for reservation in (held, paying, fresh):
        for seat in reservation.seats:
            world.seats.values[("show-1", seat)] = reservation.id
    assert await world.container.expire_due_reservations.execute() == 2
    for reservation in (held, paying):
        current = world.reservations.current(reservation.id)
        assert current.status is ReservationStatus.EXPIRED and current.settled is True and current.version == 4
        assert set(world.held_by(reservation).values()) == {"A"}
    assert world.status("r-fresh") is ReservationStatus.HELD
    assert world.seats.value("show-1", 3, 1) == "r-fresh"
    await world.runner.run_all()
    assert sorted(world.outbox.types()) == ["reservation.expired", "reservation.expired"]
    assert sorted(event.target for event in world.publisher.of_type("reservation.expired")) == ["alice", "alice"]


async def test_released_event_lists_only_seats_whose_cas_succeeded(world):
    world.open_showtime()
    reservation = _place(world, "r-1", ReservationStatus.HELD, [(1, 1), (1, 2)], expires_in=0)
    world.seats.values[("show-1", Seat(1, 1))] = "r-1"
    await world.container.expire_due_reservations.execute()
    await world.runner.run_all()
    released = world.publisher.of_type("seats.released")
    assert released[0].data["seats"] == [{"row": 1, "col": 1}]
    assert world.seats.value("show-1", 1, 2) == "A"
    assert reservation.id in world.reservations.entries


async def test_expire_without_any_released_seat_publishes_no_seat_event(world):
    world.open_showtime()
    _place(world, "r-1", ReservationStatus.HELD, [(1, 1)], expires_in=0)
    await world.container.expire_due_reservations.execute()
    await world.runner.run_all()
    assert world.publisher.of_type("seats.released") == []
    assert len(world.publisher.of_type("reservation.expired")) == 1


async def test_two_reapers_racing_produce_one_winner_and_one_set_of_events(world):
    world.open_showtime()
    reservation = _place(world, "r-1", ReservationStatus.HELD, [(1, 1)], expires_in=0)
    world.seats.values[("show-1", Seat(1, 1))] = "r-1"
    other_replica = ExpireDueReservations(world.reservations, world.container.expire_due_reservations._transitions, world.clock)

    async def other_replica_wins(_current, _new):
        assert await other_replica.execute() == 1

    world.reservations.before_replace = other_replica_wins
    assert await world.container.expire_due_reservations.execute() == 0
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.expired"]
    assert len(world.publisher.of_type("seats.released")) == 1
    assert len(world.publisher.of_type("reservation.expired")) == 1
    assert world.reservations.current(reservation.id).version == 4


async def test_expire_cas_applied_but_reported_lost_is_treated_as_won(world):
    world.open_showtime()
    reservation = _place(world, "r-1", ReservationStatus.HELD, [(1, 1), (1, 2)], expires_in=0)
    for seat in reservation.seats:
        world.seats.values[("show-1", seat)] = "r-1"
    world.reservations.report_lost_after_applying = 1
    assert await world.container.expire_due_reservations.execute() == 1
    current = world.reservations.current("r-1")
    assert current.status is ReservationStatus.EXPIRED and current.settled is True
    assert set(world.held_by(reservation).values()) == {"A"}
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.expired"]
    assert len(world.publisher.of_type("seats.released")) == 1
    assert len(world.publisher.of_type("reservation.expired")) == 1


async def test_two_reapers_expiring_in_the_same_millisecond_produce_exactly_one_winner_and_one_event(world):
    world.open_showtime()
    reservation = _place(world, "r-1", ReservationStatus.HELD, [(1, 1), (1, 2)], expires_in=0)
    for seat in reservation.seats:
        world.seats.values[("show-1", seat)] = "r-1"
    transitions = world.container.expire_due_reservations._transitions
    other_replica = ExpireDueReservations(world.reservations, Transitions(world.reservations, world.seats, transitions._side_effects, world.clock, Writer("actor-b", FakeNonces())), world.clock)
    a_wrote = asyncio.Event()
    release_a = asyncio.Event()

    async def b_waits_for_a(_current, _new):
        await a_wrote.wait()

    async def a_pauses_after_its_cas(operation, _seat):
        if operation == "release" and not a_wrote.is_set():
            a_wrote.set()
            await release_a.wait()

    world.reservations.before_replace = b_waits_for_a
    replica_b = asyncio.create_task(other_replica.execute())
    await asyncio.sleep(0)
    world.seats.before_cas = a_pauses_after_its_cas
    replica_a = asyncio.create_task(world.container.expire_due_reservations.execute())
    assert await replica_b == 0
    release_a.set()
    assert await replica_a == 1
    current = world.reservations.current("r-1")
    assert current.status is ReservationStatus.EXPIRED and current.settled is True and current.actor == "actor-a"
    assert set(world.held_by(reservation).values()) == {"A"}
    await world.runner.run_all()
    assert len(world.publisher.of_type("reservation.expired")) == 1
    assert len(world.publisher.of_type("seats.released")) == 1
    assert world.outbox.types() == ["reservation.expired"]


async def test_every_write_carries_the_actor_and_a_fresh_nonce(world):
    world.open_showtime()
    reservation = await world.reserve([(1, 1)])
    created = world.reservations.current(reservation.id)
    await world.container.cancel_reservation.execute(reservation.id, "alice")
    cancelled = world.reservations.current(reservation.id)
    assert created.actor == cancelled.actor == "actor-a"
    assert created.nonce and cancelled.nonce and created.nonce != cancelled.nonce


async def test_reaper_does_not_touch_terminal_reservations(world):
    world.open_showtime()
    _place(world, "r-sold", ReservationStatus.SOLD, [(1, 1)], expires_in=-1000, settled=True)
    assert await world.container.expire_due_reservations.execute() == 0
    assert world.status("r-sold") is ReservationStatus.SOLD


async def test_repair_sells_seats_of_an_unsettled_sale(world):
    world.open_showtime()
    reservation = _place(world, "r-1", ReservationStatus.SOLD, [(1, 1), (1, 2)], updated_ago=6000)
    world.seats.values[("show-1", Seat(1, 1))] = "r-1"
    world.seats.values[("show-1", Seat(1, 2))] = "S"
    assert await world.container.repair_unsettled_reservations.execute() == 1
    assert set(world.held_by(reservation).values()) == {"S"}
    assert world.reservations.current("r-1").settled is True
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.sold"]
    assert world.publisher.of_type("seats.sold")[0].data == {"showtime_id": "show-1", "seats": [{"row": 1, "col": 1}]}


async def test_repair_releases_seats_of_unsettled_expired_and_cancelled(world):
    world.open_showtime()
    expired = _place(world, "r-exp", ReservationStatus.EXPIRED, [(1, 1)], updated_ago=6000, expires_in=-6000)
    cancelled = _place(world, "r-can", ReservationStatus.CANCELLED, [(2, 2)], updated_ago=6000)
    world.seats.values[("show-1", Seat(1, 1))] = "r-exp"
    world.seats.values[("show-1", Seat(2, 2))] = "r-can"
    assert await world.container.repair_unsettled_reservations.execute() == 2
    assert world.seats.value("show-1", 1, 1) == "A" and world.seats.value("show-1", 2, 2) == "A"
    assert world.reservations.current(expired.id).settled and world.reservations.current(cancelled.id).settled
    await world.runner.run_all()
    reasons = sorted(event.data["reason"] for event in world.publisher.of_type("seats.released"))
    assert reasons == ["cancelled", "expired"]


async def test_repair_waits_for_the_grace_period(world):
    world.open_showtime()
    _place(world, "r-1", ReservationStatus.SOLD, [(1, 1)], updated_ago=4999)
    world.seats.values[("show-1", Seat(1, 1))] = "r-1"
    assert await world.container.repair_unsettled_reservations.execute() == 0
    assert world.seats.value("show-1", 1, 1) == "r-1"


async def test_repair_never_turns_a_released_seat_into_sold(world):
    world.open_showtime()
    _place(world, "r-1", ReservationStatus.SOLD, [(1, 1)], updated_ago=6000)
    world.seats.values[("show-1", Seat(1, 1))] = "other-reservation"
    await world.container.repair_unsettled_reservations.execute()
    assert world.seats.value("show-1", 1, 1) == "other-reservation"


async def test_purge_removes_only_old_settled_terminal_entries(world):
    world.open_showtime()
    hour = 3600 * 1000
    _place(world, "old-settled", ReservationStatus.EXPIRED, [(1, 1)], settled=True, updated_ago=hour)
    _place(world, "old-unsettled", ReservationStatus.EXPIRED, [(1, 2)], settled=False, updated_ago=hour)
    _place(world, "new-settled", ReservationStatus.SOLD, [(1, 3)], settled=True, updated_ago=hour - 1)
    _place(world, "old-active", ReservationStatus.HELD, [(1, 4)], updated_ago=hour)
    assert await world.container.purge_retained_reservations.execute() == 1
    assert sorted(world.reservations.entries) == ["new-settled", "old-active", "old-unsettled"]


async def test_settle_retries_when_payment_service_changed_the_entry(world):
    world.open_showtime()
    reservation = _place(world, "r-1", ReservationStatus.HELD, [(1, 1)], expires_in=0)
    world.seats.values[("show-1", Seat(1, 1))] = "r-1"
    calls = {"n": 0}
    original = world.reservations.replace

    async def refund_lands_between(current, new):
        calls["n"] += 1
        if calls["n"] == 2:
            stored = world.reservations.entries[new.id]
            world.reservations.put(replace(stored.reservation, version=stored.reservation.version + 1))
        return await original(current, new)

    world.reservations.replace = refund_lands_between
    await world.container.expire_due_reservations.execute()
    current = world.reservations.current(reservation.id)
    assert current.status is ReservationStatus.EXPIRED and current.settled is True


async def test_sse_goes_to_the_publisher_and_only_persistence_goes_to_the_runner(world):
    world.open_showtime()
    reservation = await world.reserve([(1, 1)])
    await world.container.cancel_reservation.execute(reservation.id, "alice")
    expiring = _place(world, "r-exp", ReservationStatus.HELD, [(2, 1)], expires_in=0)
    world.seats.values[("show-1", Seat(2, 1))] = expiring.id
    await world.container.expire_due_reservations.execute()
    assert world.runner.kinds == ["persist", "persist", "persist"]
    assert sorted(world.publisher.types()) == ["reservation.expired", "seats.held", "seats.released", "seats.released"]
    await world.runner.run_all()
    assert "reservation.confirmed" in world.publisher.types()
