import json

from hazelcast.core import HazelcastJsonValue

from payment.core.entities.reservation import Payment, Reservation, ReservationStatus
from payment.core.entities.seat import Seat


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
        "payments": [{"ref": payment.ref, "result": payment.result, "reason": payment.reason, "recorded_at": payment.recorded_at} for payment in reservation.payments],
        "version": reservation.version,
        "created_at": reservation.created_at,
        "updated_at": reservation.updated_at,
        "actor": reservation.actor,
        "nonce": reservation.nonce,
    }


def encode_reservation(reservation: Reservation) -> HazelcastJsonValue:
    return HazelcastJsonValue(json.dumps(reservation_to_dict(reservation), separators=(",", ":")))


def decode_reservation(raw: dict) -> Reservation:
    return Reservation(
        id=raw["id"],
        showtime_id=raw["showtime_id"],
        user_id=raw["user_id"],
        seats=tuple(Seat(row, col) for row, col in raw["seats"]),
        amount=raw["amount"],
        status=ReservationStatus(raw["status"]),
        expires_at=raw["expires_at"],
        settled=raw["settled"],
        payments=tuple(Payment(payment["ref"], payment["result"], payment.get("reason"), payment["recorded_at"]) for payment in raw.get("payments", [])),
        version=raw["version"],
        created_at=raw["created_at"],
        updated_at=raw["updated_at"],
        actor=raw.get("actor", ""),
        nonce=raw.get("nonce", ""),
    )

