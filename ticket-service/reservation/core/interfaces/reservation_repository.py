from abc import ABC, abstractmethod

from reservation.core.entities.reservation import Reservation, StoredReservation


class ReservationRepository(ABC):
    @abstractmethod
    async def get(self, reservation_id: str) -> StoredReservation | None: ...

    @abstractmethod
    async def create(self, reservation: Reservation) -> StoredReservation: ...

    @abstractmethod
    async def replace(self, current: StoredReservation, new: Reservation) -> StoredReservation | None: ...

    @abstractmethod
    async def find_written(self, written: Reservation) -> StoredReservation | None: ...

    @abstractmethod
    async def remove(self, current: StoredReservation) -> bool: ...

    @abstractmethod
    async def find_due(self, now_ms: int) -> list[StoredReservation]: ...

    @abstractmethod
    async def find_unsettled(self, updated_before_ms: int) -> list[StoredReservation]: ...

    @abstractmethod
    async def find_retained(self, updated_before_ms: int) -> list[StoredReservation]: ...
