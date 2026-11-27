from reservation.core.entities.seat import Seat


def seat_key(showtime_id: str, seat: Seat) -> str:
    return f"{showtime_id}:{seat.row}-{seat.col}"
