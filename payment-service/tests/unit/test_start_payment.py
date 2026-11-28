import pytest

from payment.core.entities.reservation import ReservationStatus
from payment.core.errors.errors import AlreadyPaid, ReservationExpired, ReservationNotActive, ReservationNotFound
from tests.unit.fakes import EXTENSION_S, HOLD_MS, START_MS


async def test_start_moves_held_to_paying_with_one_extension(world):
    world.place()
    paying = await world.start()
    assert paying.status is ReservationStatus.PAYING
    assert paying.expires_at == START_MS + HOLD_MS + EXTENSION_S * 1000
    assert paying.version == 2
    assert world.reservations.current("r-1") == paying
    assert world.seat_values() == {"r-1"}
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.payment_started"]
    started = world.publisher.of_type("reservation.payment_started")[0]
    assert started.target == "alice" and started.version == 2
    assert started.data == {"reservation_id": "r-1", "expires_at": "2025-11-27T08:08:00.000Z"}


async def test_repeated_start_never_extends_twice(world):
    world.place()
    results = [await world.start() for _ in range(5)]
    assert {r.expires_at for r in results} == {START_MS + HOLD_MS + EXTENSION_S * 1000}
    assert world.reservations.current("r-1").version == 2
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.payment_started"]
    assert len(world.publisher.events) == 1


async def test_concurrent_start_loser_rereads_and_returns_the_winners_deadline(world):
    world.place()

    async def other_start_wins_a_millisecond_earlier(_current, _new):
        world.clock.advance(-1)
        await world.container.start_payment.execute("r-1", "alice")
        world.clock.advance(1)

    world.reservations.before_replace = other_start_wins_a_millisecond_earlier
    result = await world.start()
    assert result.expires_at == START_MS + HOLD_MS + EXTENSION_S * 1000
    assert world.reservations.current("r-1").version == 2
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.payment_started"]


async def test_concurrent_starts_in_the_same_millisecond_extend_once_but_both_publish(world):
    world.place()

    async def other_start_wins_in_the_same_millisecond(_current, _new):
        await world.container.start_payment.execute("r-1", "alice")

    world.reservations.before_replace = other_start_wins_in_the_same_millisecond
    result = await world.start()
    assert result.expires_at == START_MS + HOLD_MS + EXTENSION_S * 1000
    assert world.reservations.current("r-1").version == 2
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.payment_started", "reservation.payment_started"]
    assert len(world.publisher.of_type("reservation.payment_started")) == 2


async def test_start_on_sold_is_already_paid(world):
    world.place(ReservationStatus.SOLD)
    with pytest.raises(AlreadyPaid):
        await world.start()


@pytest.mark.parametrize("status", [ReservationStatus.EXPIRED, ReservationStatus.CANCELLED])
async def test_start_on_ended_reservation_is_not_active(world, status):
    world.place(status)
    with pytest.raises(ReservationNotActive) as raised:
        await world.start()
    assert raised.value.details["status"] == status.value


async def test_start_after_deadline_expires_the_hold(world):
    world.place()
    world.clock.advance(HOLD_MS)
    with pytest.raises(ReservationExpired):
        await world.start()
    current = world.reservations.current("r-1")
    assert current.status is ReservationStatus.EXPIRED and current.settled is True and current.version == 2
    assert world.seat_values() == {"A"}
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.expired"]
    assert world.publisher.types() == ["reservation.expired", "seats.released"]
    assert world.publisher.of_type("seats.released")[0].data["reason"] == "expired"


async def test_start_on_paying_past_deadline_expires_it(world):
    world.place(ReservationStatus.PAYING)
    world.clock.advance(HOLD_MS + 1)
    with pytest.raises(ReservationExpired):
        await world.start()
    assert world.reservations.current("r-1").status is ReservationStatus.EXPIRED


async def test_start_one_millisecond_before_deadline_still_extends(world):
    world.place()
    world.clock.advance(HOLD_MS - 1)
    paying = await world.start()
    assert paying.expires_at == START_MS + HOLD_MS + EXTENSION_S * 1000


@pytest.mark.parametrize("user", ["mallory"])
async def test_start_by_other_user_is_not_found(world, user):
    world.place()
    with pytest.raises(ReservationNotFound):
        await world.start(user)
    assert world.reservations.current("r-1").status is ReservationStatus.HELD


async def test_start_on_missing_reservation_is_not_found(world):
    with pytest.raises(ReservationNotFound):
        await world.start()
