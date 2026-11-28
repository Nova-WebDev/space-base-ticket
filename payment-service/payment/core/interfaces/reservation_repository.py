from abc import ABC, abstractmethod

from payment.core.entities.reservation import Reservation, StoredReservation


class ReservationRepository(ABC):
    @abstractmethod
    async def get(self, reservation_id: str) -> StoredReservation | None: ...

    @abstractmethod
    async def replace(self, current: StoredReservation, new: Reservation) -> StoredReservation | None: ...

    @abstractmethod
    async def find_written(self, written: Reservation) -> StoredReservation | None: ...
