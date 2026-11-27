import json

from hazelcast.core import HazelcastJsonValue

from reservation.core.entities.reservation import Payment, Reservation, ReservationStatus
from reservation.core.entities.seat import Seat
from reservation.core.entities.showtime import Showtime, ShowtimeStatus


def reservation_to_dict(reservation: Reservation) -> dict:
    return {
        "id": reservation.id,
        "showtime_id": reservation.showtime_id,
        "user_id": reservation.user_id,
        "seats": [[seat.row, seat.col] for seat in reservation.seats],
        "amount": reservation.amount,
        "status": reservation.status.value,
        "expires_at": reservation.expires_at,
        "settled": reservation.settled,
        "payment": None if reservation.payment is None else {"ref": reservation.payment.ref, "result": reservation.payment.result, "reason": reservation.payment.reason},
        "version": reservation.version,
        "created_at": reservation.created_at,
        "updated_at": reservation.updated_at,
    }


def encode_reservation(reservation: Reservation) -> HazelcastJsonValue:
    return HazelcastJsonValue(json.dumps(reservation_to_dict(reservation), separators=(",", ":")))


def decode_reservation(raw: dict) -> Reservation:
    payment = raw.get("payment")
    return Reservation(
        id=raw["id"],
        showtime_id=raw["showtime_id"],
        user_id=raw["user_id"],
        seats=tuple(Seat(row, col) for row, col in raw["seats"]),
        amount=raw["amount"],
        status=ReservationStatus(raw["status"]),
        expires_at=raw["expires_at"],
        settled=raw["settled"],
        payment=None if payment is None else Payment(payment["ref"], payment["result"], payment.get("reason")),
        version=raw["version"],
        created_at=raw["created_at"],
        updated_at=raw["updated_at"],
    )


def decode_showtime(raw: dict) -> Showtime:
    return Showtime(
        id=raw["id"],
        title=raw["title"],
        hall=raw["hall"],
        rows=raw["rows"],
        cols=raw["cols"],
        price=raw["price"],
        status=ShowtimeStatus(raw["status"]),
    )
