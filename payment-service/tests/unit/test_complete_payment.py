import pytest

from payment.core.entities.reservation import Payment, ReservationStatus
from payment.core.errors.errors import AlreadyPaid, InvalidPaymentRequest, PaymentNotStarted, PaymentTooLate, ReservationNotFound
from tests.unit.fakes import EXTENSION_S, HOLD_MS


async def _paying(world):
    world.place()
    paying = await world.start()
    await world.runner.run_all()
    world.outbox.events.clear()
    world.publisher.events.clear()
    return paying


async def test_complete_in_time_sells_every_seat(world):
    await _paying(world)
    sold = await world.complete("pay-1")
    assert sold.status is ReservationStatus.SOLD
    assert sold.payment == Payment("pay-1", "paid", None)
    current = world.reservations.current("r-1")
    assert current.settled is True and current.version == 3
    assert world.seat_values() == {"S"}
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.sold"]
    assert world.publisher.types() == ["reservation.paid", "seats.sold"]
    assert world.publisher.of_type("reservation.paid")[0].data == {"reservation_id": "r-1", "payment_ref": "pay-1"}
    assert world.publisher.of_type("reservation.paid")[0].target == "alice"
    assert world.publisher.of_type("seats.sold")[0].data == {"showtime_id": "show-1", "seats": [{"row": 1, "col": 1}, {"row": 1, "col": 2}]}


async def test_repeating_complete_returns_the_stored_outcome(world):
    await _paying(world)
    first = await world.complete("pay-1")
    await world.runner.run_all()
    events = len(world.publisher.events)
    again = await world.complete("pay-1")
    assert (again.status, again.payment, again.version) == (first.status, first.payment, first.version)
    assert again.settled is True
    await world.runner.run_all()
    assert len(world.publisher.events) == events


async def test_complete_with_a_different_ref_after_sale_is_already_paid(world):
    await _paying(world)
    await world.complete("pay-1")
    with pytest.raises(AlreadyPaid):
        await world.complete("pay-2")


async def test_complete_without_start_is_payment_not_started(world):
    world.place()
    with pytest.raises(PaymentNotStarted) as raised:
        await world.complete()
    assert raised.value.details["status"] == "held"
    assert world.reservations.current("r-1").status is ReservationStatus.HELD


async def test_complete_without_start_after_deadline_expires_the_hold(world):
    world.place()
    world.clock.advance(HOLD_MS)
    with pytest.raises(PaymentNotStarted) as raised:
        await world.complete()
    assert raised.value.details["status"] == "expired"
    assert world.reservations.current("r-1").status is ReservationStatus.EXPIRED
    assert world.seat_values() == {"A"}


async def test_late_complete_refunds_and_releases(world):
    await _paying(world)
    world.clock.advance(HOLD_MS + EXTENSION_S * 1000)
    with pytest.raises(PaymentTooLate) as raised:
        await world.complete("pay-1")
    assert raised.value.details == {"reservation_id": "r-1", "payment_ref": "pay-1", "refund": {"amount": 2000, "reason": "hold expired before payment completed"}}
    current = world.reservations.current("r-1")
    assert current.status is ReservationStatus.EXPIRED and current.settled is True
    assert current.payment == Payment("pay-1", "refunded", "hold expired before payment completed")
    assert world.seat_values() == {"A"}
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.expired"]
    assert world.publisher.types() == ["reservation.payment_failed", "seats.released"]
    failed = world.publisher.of_type("reservation.payment_failed")[0]
    assert failed.data == {"reservation_id": "r-1", "payment_ref": "pay-1", "refund": {"amount": 2000, "reason": "hold expired before payment completed"}}


async def test_repeating_a_late_complete_returns_the_stored_refund(world):
    await _paying(world)
    world.clock.advance(HOLD_MS + EXTENSION_S * 1000)
    with pytest.raises(PaymentTooLate) as first:
        await world.complete("pay-1")
    await world.runner.run_all()
    events = len(world.publisher.events)
    version = world.reservations.current("r-1").version
    with pytest.raises(PaymentTooLate) as second:
        await world.complete("pay-1")
    assert second.value.details == first.value.details
    assert world.reservations.current("r-1").version == version
    await world.runner.run_all()
    assert len(world.publisher.events) == events


@pytest.mark.parametrize(("status", "persisted"), [(ReservationStatus.EXPIRED, "reservation.expired"), (ReservationStatus.CANCELLED, "reservation.cancelled")])
async def test_payment_for_ended_reservation_records_a_refund(world, status, persisted):
    world.place(status, settled=True)
    with pytest.raises(PaymentTooLate) as raised:
        await world.complete("pay-9")
    assert raised.value.details["refund"] == {"amount": 2000, "reason": "reservation was not active when payment arrived"}
    current = world.reservations.current("r-1")
    assert current.status is status and current.version == 2 and current.settled is True
    assert current.payment == Payment("pay-9", "refunded", "reservation was not active when payment arrived")
    await world.runner.run_all()
    assert world.outbox.types() == [persisted]
    assert world.publisher.types() == ["reservation.payment_failed"]


async def test_complete_exactly_at_the_deadline_is_too_late(world):
    paying = await _paying(world)
    world.clock.current_ms = paying.expires_at
    with pytest.raises(PaymentTooLate):
        await world.complete()


async def test_complete_one_millisecond_before_the_deadline_sells(world):
    paying = await _paying(world)
    world.clock.current_ms = paying.expires_at - 1
    assert (await world.complete()).status is ReservationStatus.SOLD


async def test_lost_sale_cas_to_the_reaper_becomes_a_refund(world):
    await _paying(world)

    async def reaper_expires_first(current, _new):
        expired = current.reservation.transition(ReservationStatus.EXPIRED, world.clock.now_ms())
        world.reservations.put(expired)

    world.reservations.before_replace = reaper_expires_first
    with pytest.raises(PaymentTooLate) as raised:
        await world.complete("pay-1")
    assert raised.value.details["refund"]["reason"] == "reservation was not active when payment arrived"
    assert world.reservations.current("r-1").status is ReservationStatus.EXPIRED
    assert world.reservations.current("r-1").payment.result == "refunded"


async def test_lost_late_cas_to_an_identical_complete_returns_paid(world):
    paying = await _paying(world)

    async def same_payment_sells_first(current, _new):
        sold = current.reservation.transition(ReservationStatus.SOLD, world.clock.now_ms(), payment=Payment("pay-1", "paid", None))
        world.reservations.put(sold)

    world.clock.current_ms = paying.expires_at
    world.reservations.before_replace = same_payment_sells_first
    result = await world.complete("pay-1")
    assert result.status is ReservationStatus.SOLD


@pytest.mark.parametrize("ref", ["", "   ", "x" * 201])
async def test_invalid_payment_ref_is_rejected(world, ref):
    await _paying(world)
    with pytest.raises(InvalidPaymentRequest):
        await world.complete(ref)


async def test_complete_by_other_user_is_not_found(world):
    await _paying(world)
    with pytest.raises(ReservationNotFound):
        await world.complete(user="mallory")
    assert world.reservations.current("r-1").status is ReservationStatus.PAYING


async def test_full_happy_path_with_one_extension(world):
    world.place()
    await world.start()
    await world.start()
    world.clock.advance(HOLD_MS + EXTENSION_S * 1000 - 1)
    assert (await world.complete()).status is ReservationStatus.SOLD
