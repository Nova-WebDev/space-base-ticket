import pytest

from reservation.core.entities.reservation import ReservationStatus
from reservation.core.entities.seat import Seat
from reservation.core.entities.showtime import ShowtimeStatus
from reservation.core.errors.errors import InvalidSeats, SaleNotOpen, SeatsUnavailable, ShowtimeNotFound


async def test_reserve_holds_every_seat_and_writes_a_held_entry(world):
    world.open_showtime(price=1500)
    reservation = await world.reserve([(2, 3), (2, 4)])
    stored = world.reservations.current(reservation.id)
    assert stored.status is ReservationStatus.HELD
    assert stored.amount == 3000
    assert stored.expires_at == world.clock.now_ms() + 300_000
    assert stored.version == 1 and stored.settled is False and stored.payments == ()
    assert set(world.held_by(reservation).values()) == {reservation.id}


async def test_reservation_entry_is_written_before_any_seat(world):
    world.open_showtime()
    reservation = await world.reserve([(1, 1), (1, 2)])
    assert world.log[0] == ("create", reservation.id)
    assert all(entry[0] == "acquire" for entry in world.log[1:])


async def test_seats_are_acquired_in_sorted_order_and_stored_sorted(world):
    world.open_showtime()
    reservation = await world.reserve([(3, 1), (1, 2), (1, 1), (2, 5)])
    acquired = [entry[1] for entry in world.log if entry[0] == "acquire"]
    assert acquired == [Seat(1, 1), Seat(1, 2), Seat(2, 5), Seat(3, 1)]
    assert list(reservation.seats) == acquired


async def test_failure_on_third_of_four_seats_rolls_back_everything(world):
    world.open_showtime()
    world.seats.values[("show-1", Seat(1, 3))] = "someone-else"
    with pytest.raises(SeatsUnavailable) as raised:
        await world.reserve([(1, 4), (1, 3), (1, 2), (1, 1)])
    assert raised.value.details["seat"] == {"row": 1, "col": 3}
    assert world.seats.value("show-1", 1, 1) == "A"
    assert world.seats.value("show-1", 1, 2) == "A"
    assert world.seats.value("show-1", 1, 3) == "someone-else"
    assert world.seats.value("show-1", 1, 4) == "A"
    assert Seat(1, 4) not in [entry[1] for entry in world.log if entry[0] == "acquire"]
    assert world.reservations.entries == {}
    assert world.runner.queued == []


async def test_member_error_mid_reserve_rolls_back_and_propagates(world):
    world.open_showtime()
    world.seats.fail_on_acquire = Seat(1, 2)
    with pytest.raises(ConnectionError):
        await world.reserve([(1, 1), (1, 2)])
    assert world.seats.value("show-1", 1, 1) == "A"
    assert world.reservations.entries == {}
    assert world.runner.queued == []


async def test_lost_response_after_a_member_applied_the_cas_still_releases_that_seat(world):
    world.open_showtime()
    world.seats.lose_response_on_acquire = Seat(1, 2)
    with pytest.raises(ConnectionError):
        await world.reserve([(1, 1), (1, 2), (1, 3)])
    assert [world.seats.value("show-1", 1, c) for c in (1, 2, 3)] == ["A", "A", "A"]
    assert world.reservations.entries == {}
    reservation_id = "id-0001"
    releases = [call for call in world.seats.cas_calls if call[0] == "release"]
    assert releases == [("release", Seat(1, 2), reservation_id, "A"), ("release", Seat(1, 1), reservation_id, "A")]
    assert Seat(1, 3) not in [call[1] for call in world.seats.cas_calls]


async def test_acquire_applied_twice_and_reported_taken_is_verified_as_owned_and_continues(world):
    world.open_showtime()
    world.seats.report_false_after_applying_acquire = Seat(1, 2)
    reservation = await world.reserve([(1, 1), (1, 2), (1, 3)])
    assert set(world.held_by(reservation).values()) == {reservation.id}
    assert world.status(reservation.id) is ReservationStatus.HELD
    assert ("owns", Seat(1, 2), reservation.id, reservation.id) in world.seats.cas_calls
    assert [call for call in world.seats.cas_calls if call[0] == "release"] == []


async def test_seat_held_by_another_reservation_fails_the_ownership_check_and_rolls_back(world):
    world.open_showtime()
    world.seats.values[("show-1", Seat(1, 2))] = "someone-else"
    with pytest.raises(SeatsUnavailable):
        await world.reserve([(1, 1), (1, 2)])
    assert ("owns", Seat(1, 2), "id-0001", "id-0001") in world.seats.cas_calls
    assert world.seats.value("show-1", 1, 1) == "A"
    assert world.seats.value("show-1", 1, 2) == "someone-else"
    assert world.reservations.entries == {}


async def test_release_of_the_conflicting_seat_never_touches_another_reservations_hold(world):
    world.open_showtime()
    world.seats.values[("show-1", Seat(1, 2))] = "someone-else"
    with pytest.raises(SeatsUnavailable):
        await world.reserve([(1, 1), (1, 2)])
    assert world.seats.value("show-1", 1, 2) == "someone-else"
    assert ("release", Seat(1, 2), "id-0001", "A") in world.seats.cas_calls


async def test_rollback_tries_every_seat_and_keeps_the_entry_when_a_release_errors(world):
    world.open_showtime()
    world.seats.lose_response_on_acquire = Seat(1, 3)
    world.seats.fail_on_release = Seat(1, 2)
    with pytest.raises(ConnectionError):
        await world.reserve([(1, 1), (1, 2), (1, 3)])
    reservation_id = "id-0001"
    assert world.seats.value("show-1", 1, 1) == "A"
    assert world.seats.value("show-1", 1, 3) == "A"
    assert world.seats.value("show-1", 1, 2) == reservation_id
    assert world.status(reservation_id) is ReservationStatus.HELD
    world.seats.fail_on_release = None
    world.clock.advance(300_000)
    assert await world.container.expire_due_reservations.execute() == 1
    assert [world.seats.value("show-1", 1, c) for c in (1, 2, 3)] == ["A", "A", "A"]
    assert world.status(reservation_id) is ReservationStatus.EXPIRED


async def test_seat_conflict_rollback_with_a_failing_release_still_returns_conflict(world):
    world.open_showtime()
    world.seats.values[("show-1", Seat(1, 3))] = "someone-else"
    world.seats.fail_on_release = Seat(1, 1)
    with pytest.raises(SeatsUnavailable):
        await world.reserve([(1, 1), (1, 2), (1, 3)])
    reservation_id = "id-0001"
    assert world.seats.value("show-1", 1, 2) == "A"
    assert world.seats.value("show-1", 1, 1) == reservation_id
    assert world.status(reservation_id) is ReservationStatus.HELD


async def test_hold_expiring_during_acquisition_is_rolled_back(world):
    world.open_showtime()

    async def slow_member(operation, seat):
        if operation == "acquire" and seat == Seat(1, 2):
            world.clock.advance(300_000)

    world.seats.before_cas = slow_member
    with pytest.raises(SeatsUnavailable) as raised:
        await world.reserve([(1, 1), (1, 2)])
    assert raised.value.details["reason"] == "hold_expired_during_reserve"
    assert world.seats.value("show-1", 1, 1) == "A" and world.seats.value("show-1", 1, 2) == "A"
    assert world.reservations.entries == {}


@pytest.mark.parametrize(
    ("seats", "detail_key"),
    [
        ([], "count"),
        ([(1, c) for c in range(1, 8)], "count"),
        ([(1, 1), (1, 1)], "seat"),
        ([(0, 1)], "seat"),
        ([(1, 6)], "seat"),
        ([(6, 1)], "seat"),
    ],
)
async def test_invalid_seat_requests_create_nothing(world, seats, detail_key):
    world.open_showtime(rows=5, cols=5)
    with pytest.raises(InvalidSeats) as raised:
        await world.reserve(seats)
    assert detail_key in raised.value.details
    assert world.reservations.entries == {}
    assert world.log == []


async def test_six_seats_is_the_maximum_allowed(world):
    world.open_showtime(rows=5, cols=6)
    reservation = await world.reserve([(1, c) for c in range(1, 7)])
    assert len(reservation.seats) == 6


async def test_unknown_showtime_is_not_found(world):
    with pytest.raises(ShowtimeNotFound):
        await world.reserve([(1, 1)])


async def test_loading_showtime_is_not_open(world):
    world.open_showtime(status=ShowtimeStatus.LOADING)
    with pytest.raises(SaleNotOpen):
        await world.reserve([(1, 1)])
    assert world.reservations.entries == {}


async def test_sold_seat_cannot_be_reserved(world):
    world.open_showtime()
    world.seats.values[("show-1", Seat(1, 1))] = "S"
    with pytest.raises(SeatsUnavailable):
        await world.reserve([(1, 1)])
    assert world.seats.value("show-1", 1, 1) == "S"


async def test_missing_seat_key_fails_closed(world):
    world.open_showtime()
    del world.seats.values[("show-1", Seat(2, 2))]
    with pytest.raises(SeatsUnavailable):
        await world.reserve([(2, 2)])


async def test_double_click_second_request_conflicts(world):
    world.open_showtime()
    first = await world.reserve([(1, 1), (1, 2)])
    with pytest.raises(SeatsUnavailable):
        await world.reserve([(1, 1), (1, 2)])
    assert set(world.held_by(first).values()) == {first.id}
    assert list(world.reservations.entries) == [first.id]


async def test_overlapping_requests_never_hold_half_of_each_other(world):
    world.open_showtime()
    first = await world.reserve([(1, 2), (1, 3)], user="alice")
    with pytest.raises(SeatsUnavailable) as raised:
        await world.reserve([(1, 1), (1, 2)], user="bob")
    assert raised.value.details["seat"] == {"row": 1, "col": 2}
    assert world.seats.value("show-1", 1, 1) == "A"
    assert set(world.held_by(first).values()) == {first.id}


async def test_correctness_never_comes_from_the_near_cached_view(world):
    world.open_showtime()
    world.seats.values[("show-1", Seat(1, 1))] = "held-by-bob"
    world.seats.stale_view[("show-1", Seat(1, 1))] = "A"
    seat_map = await world.container.get_seat_map.execute("show-1")
    assert next(view.state.value for view in seat_map.seats if view.seat == Seat(1, 1)) == "available"
    with pytest.raises(SeatsUnavailable):
        await world.reserve([(1, 1)])
    assert world.seats.value("show-1", 1, 1) == "held-by-bob"


async def test_persistence_runs_in_the_background_and_sse_is_only_enqueued(world):
    world.open_showtime()
    reservation = await world.reserve([(1, 1)])
    assert world.outbox.events == []
    assert world.publisher.types() == ["seats.held"]
    assert len(world.runner.queued) == 1
    assert await world.runner.run_all() == []
    assert world.outbox.types() == ["reservation.created"]
    assert world.outbox.events[0].reservation == reservation
    held = world.publisher.of_type("seats.held")[0]
    assert held.target == "*"
    assert held.data == {"showtime_id": "show-1", "seats": [{"row": 1, "col": 1}]}
    confirmed = world.publisher.of_type("reservation.confirmed")[0]
    assert confirmed.target == "alice"
    assert confirmed.version == 1
    assert confirmed.data == {"reservation_id": reservation.id, "showtime_id": "show-1", "seats": [{"row": 1, "col": 1}], "amount": 1000, "expires_at": "2025-11-27T08:05:00.000Z"}


async def test_confirmation_waits_for_persistence(world):
    world.open_showtime()
    await world.reserve([(1, 1)])
    world.outbox.failures_left = 1
    errors = await world.runner.run_all()
    assert len(errors) == 1
    assert world.publisher.types() == ["seats.held"]
