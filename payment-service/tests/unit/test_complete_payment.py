import asyncio

import pytest

from payment.core.entities.reservation import Payment, ReservationStatus
from payment.core.errors.errors import AlreadyPaid, InvalidPaymentRequest, PaymentTooLate, ReservationNotFound
from tests.unit.fakes import EXTENSION_S, HOLD_MS, START_MS

EXPIRED_REASON = "hold expired before payment completed"
NOT_ACTIVE_REASON = "reservation was not active when payment arrived"
ALREADY_PAID_REASON = "reservation was already paid with another payment"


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
    assert sold.payments == (Payment("pay-1", "paid", None, START_MS),)
    current = world.reservations.current("r-1")
    assert current.settled is True and current.version == 3
    assert world.seat_values() == {"S"}
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.sold"]
    assert world.publisher.types() == ["reservation.paid", "seats.sold"]
    assert world.publisher.of_type("reservation.paid")[0].data == {"reservation_id": "r-1", "payment_ref": "pay-1"}
    assert world.publisher.of_type("reservation.paid")[0].target == "alice"
    assert world.publisher.of_type("seats.sold")[0].data == {"showtime_id": "show-1", "seats": [{"row": 1, "col": 1}, {"row": 1, "col": 2}]}


async def test_complete_on_a_held_reservation_sells_it_without_start(world):
    world.place()
    sold = await world.complete("pay-1")
    assert sold.status is ReservationStatus.SOLD and sold.version == 2
    assert sold.payments == (Payment("pay-1", "paid", None, START_MS),)
    assert world.reservations.current("r-1").settled is True
    assert world.seat_values() == {"S"}
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.sold"]
    assert world.publisher.types() == ["reservation.paid", "seats.sold"]


async def test_complete_on_a_due_held_reservation_expires_it_and_records_a_refund(world):
    world.place()
    world.clock.advance(HOLD_MS)
    with pytest.raises(PaymentTooLate) as raised:
        await world.complete("pay-1")
    assert raised.value.details == {"reservation_id": "r-1", "payment_ref": "pay-1", "refund": {"amount": 2000, "reason": EXPIRED_REASON}}
    current = world.reservations.current("r-1")
    assert current.status is ReservationStatus.EXPIRED and current.settled is True
    assert current.payments == (Payment("pay-1", "refunded", EXPIRED_REASON, START_MS + HOLD_MS),)
    assert world.seat_values() == {"A"}
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.expired"]
    assert world.publisher.types() == ["reservation.payment_failed", "seats.released"]


async def test_repeating_complete_returns_the_stored_outcome(world):
    await _paying(world)
    first = await world.complete("pay-1")
    await world.runner.run_all()
    events = len(world.publisher.events)
    again = await world.complete("pay-1")
    assert (again.status, again.payments, again.version) == (first.status, first.payments, first.version)
    assert again.settled is True
    await world.runner.run_all()
    assert len(world.publisher.events) == events


async def test_a_different_ref_after_sale_is_already_paid_and_recorded_as_a_refund(world):
    await _paying(world)
    await world.complete("pay-1")
    await world.runner.run_all()
    world.publisher.events.clear()
    world.outbox.events.clear()
    with pytest.raises(AlreadyPaid) as raised:
        await world.complete("pay-2")
    assert raised.value.details == {"reservation_id": "r-1", "payment_ref": "pay-2", "refund": {"amount": 2000, "reason": ALREADY_PAID_REASON}}
    current = world.reservations.current("r-1")
    assert current.status is ReservationStatus.SOLD and current.settled is True
    assert [(p.ref, p.result) for p in current.payments] == [("pay-1", "paid"), ("pay-2", "refunded")]
    assert world.seat_values() == {"S"}
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.sold"]
    assert world.publisher.types() == ["reservation.payment_failed"]
    assert world.publisher.of_type("reservation.payment_failed")[0].data["payment_ref"] == "pay-2"
    version = current.version
    with pytest.raises(AlreadyPaid) as again:
        await world.complete("pay-2")
    assert again.value.details == raised.value.details
    assert world.reservations.current("r-1").version == version


async def test_late_complete_refunds_and_releases(world):
    await _paying(world)
    world.clock.advance(HOLD_MS + EXTENSION_S * 1000)
    with pytest.raises(PaymentTooLate) as raised:
        await world.complete("pay-1")
    assert raised.value.details == {"reservation_id": "r-1", "payment_ref": "pay-1", "refund": {"amount": 2000, "reason": EXPIRED_REASON}}
    current = world.reservations.current("r-1")
    assert current.status is ReservationStatus.EXPIRED and current.settled is True
    assert [(p.ref, p.result, p.reason) for p in current.payments] == [("pay-1", "refunded", EXPIRED_REASON)]
    assert world.seat_values() == {"A"}
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.expired"]
    assert world.publisher.types() == ["reservation.payment_failed", "seats.released"]
    failed = world.publisher.of_type("reservation.payment_failed")[0]
    assert failed.data == {"reservation_id": "r-1", "payment_ref": "pay-1", "refund": {"amount": 2000, "reason": EXPIRED_REASON}}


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


async def test_a_second_ref_after_a_refund_gets_its_own_refund_and_event(world):
    await _paying(world)
    world.clock.advance(HOLD_MS + EXTENSION_S * 1000)
    with pytest.raises(PaymentTooLate):
        await world.complete("pay-1")
    await world.runner.run_all()
    world.publisher.events.clear()
    world.outbox.events.clear()
    with pytest.raises(PaymentTooLate) as raised:
        await world.complete("pay-2")
    assert raised.value.details == {"reservation_id": "r-1", "payment_ref": "pay-2", "refund": {"amount": 2000, "reason": NOT_ACTIVE_REASON}}
    current = world.reservations.current("r-1")
    assert [(p.ref, p.result, p.reason) for p in current.payments] == [("pay-1", "refunded", EXPIRED_REASON), ("pay-2", "refunded", NOT_ACTIVE_REASON)]
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.expired"]
    assert world.publisher.types() == ["reservation.payment_failed"]
    assert world.publisher.of_type("reservation.payment_failed")[0].data["payment_ref"] == "pay-2"
    with pytest.raises(PaymentTooLate) as first_again:
        await world.complete("pay-1")
    assert first_again.value.details["refund"]["reason"] == EXPIRED_REASON


@pytest.mark.parametrize(("status", "persisted"), [(ReservationStatus.EXPIRED, "reservation.expired"), (ReservationStatus.CANCELLED, "reservation.cancelled")])
async def test_payment_for_ended_reservation_records_a_refund(world, status, persisted):
    world.place(status, settled=True)
    with pytest.raises(PaymentTooLate) as raised:
        await world.complete("pay-9")
    assert raised.value.details["refund"] == {"amount": 2000, "reason": NOT_ACTIVE_REASON}
    current = world.reservations.current("r-1")
    assert current.status is status and current.version == 2 and current.settled is True
    assert current.payments == (Payment("pay-9", "refunded", NOT_ACTIVE_REASON, START_MS),)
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
        world.reservations.put(current.reservation.transition(ReservationStatus.EXPIRED, world.clock.now_ms()))

    world.reservations.before_replace = reaper_expires_first
    with pytest.raises(PaymentTooLate) as raised:
        await world.complete("pay-1")
    assert raised.value.details["refund"]["reason"] == NOT_ACTIVE_REASON
    current = world.reservations.current("r-1")
    assert current.status is ReservationStatus.EXPIRED
    assert [(p.ref, p.result) for p in current.payments] == [("pay-1", "refunded")]


async def test_lost_late_cas_to_an_identical_ref_that_sold_returns_paid(world):
    paying = await _paying(world)

    async def same_payment_sells_first(current, _new):
        now = world.clock.now_ms() - 1
        world.reservations.put(current.reservation.transition(ReservationStatus.SOLD, now, payments=(Payment("pay-1", "paid", None, now),)))

    world.clock.current_ms = paying.expires_at
    world.reservations.before_replace = same_payment_sells_first
    result = await world.complete("pay-1")
    assert result.status is ReservationStatus.SOLD


async def test_sale_cas_applied_but_reported_lost_is_treated_as_won(world):
    await _paying(world)
    world.reservations.report_lost_after_applying = 1
    sold = await world.complete("pay-1")
    assert sold.status is ReservationStatus.SOLD
    current = world.reservations.current("r-1")
    assert current.settled is True and current.version == 3
    assert world.seat_values() == {"S"}
    await world.runner.run_all()
    assert world.outbox.types() == ["reservation.sold"]
    assert world.publisher.types() == ["reservation.paid", "seats.sold"]


async def test_refund_cas_applied_but_reported_lost_is_treated_as_won(world):
    world.place(ReservationStatus.EXPIRED, settled=True)
    world.reservations.report_lost_after_applying = 1
    with pytest.raises(PaymentTooLate):
        await world.complete("pay-9")
    assert len(world.reservations.current("r-1").payments) == 1
    await world.runner.run_all()
    assert world.publisher.types() == ["reservation.payment_failed"]


async def test_two_identical_completes_in_the_same_millisecond_have_exactly_one_winner(world):
    await _paying(world)
    a_wrote = asyncio.Event()
    release_a = asyncio.Event()

    async def b_waits_for_a(_current, _new):
        await a_wrote.wait()

    async def a_pauses_after_its_cas():
        a_wrote.set()
        await release_a.wait()

    world.reservations.before_replace = b_waits_for_a
    actor_b = asyncio.create_task(world.complete("pay-1"))
    await asyncio.sleep(0)
    world.seats.before_cas = a_pauses_after_its_cas
    actor_a = asyncio.create_task(world.complete("pay-1"))
    sold_b = await actor_b
    release_a.set()
    sold_a = await actor_a
    assert sold_a.status is ReservationStatus.SOLD and sold_b.status is ReservationStatus.SOLD
    assert sold_a.actor == "actor-p" and sold_a.nonce != ""
    assert world.seat_values() == {"S"}
    current = world.reservations.current("r-1")
    assert current.settled is True and current.version == 3
    assert [(p.ref, p.result) for p in current.payments] == [("pay-1", "paid")]
    await world.runner.run_all()
    assert len(world.publisher.of_type("reservation.paid")) == 1
    assert len(world.publisher.of_type("seats.sold")) == 1
    assert world.outbox.types() == ["reservation.sold"]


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
