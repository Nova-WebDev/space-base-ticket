import logging
from dataclasses import dataclass, replace

from reservation.core.entities.reservation import Reservation, StoredReservation
from reservation.core.interfaces.id_generator import IdGenerator
from reservation.core.interfaces.reservation_repository import ReservationRepository

log = logging.getLogger("ticket-service")


@dataclass(frozen=True)
class Writer:
    actor: str
    nonces: IdGenerator

    def stamp(self, reservation: Reservation) -> Reservation:
        return replace(reservation, actor=self.actor, nonce=self.nonces.new_id())


async def compare_and_set(reservations: ReservationRepository, current: StoredReservation, new: Reservation, writer: Writer) -> StoredReservation | None:
    stamped = writer.stamp(new)
    won = await reservations.replace(current, stamped)
    if won is not None:
        return won
    written = await reservations.find_written(stamped)
    if written is not None:
        log.warning(f"[cas] {new.id} v{new.version} reported lost but the stored entry is the one this actor wrote; treating it as won")
    return written
