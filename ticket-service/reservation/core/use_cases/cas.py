import logging

from reservation.core.entities.reservation import Reservation, StoredReservation
from reservation.core.interfaces.reservation_repository import ReservationRepository

log = logging.getLogger("ticket-service")


async def compare_and_set(reservations: ReservationRepository, current: StoredReservation, new: Reservation) -> StoredReservation | None:
    won = await reservations.replace(current, new)
    if won is not None:
        return won
    written = await reservations.find_written(new)
    if written is not None:
        log.warning(f"[cas] {new.id} v{new.version} reported lost but the stored entry is the one this actor wrote; treating it as won")
    return written
