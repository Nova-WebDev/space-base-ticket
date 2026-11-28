import logging

from reservation.core.entities.reservation import Reservation, StoredReservation
from reservation.core.entities.seat import Seat
from reservation.core.errors.errors import InvalidSeats, SaleNotOpen, SeatsUnavailable, ShowtimeNotFound
from reservation.core.interfaces.clock import Clock
from reservation.core.interfaces.id_generator import IdGenerator
from reservation.core.interfaces.reservation_repository import ReservationRepository
from reservation.core.interfaces.seat_repository import SeatRepository
from reservation.core.interfaces.showtime_repository import ShowtimeRepository
from reservation.core.use_cases.cas import Writer
from reservation.core.use_cases.side_effects import SideEffects

log = logging.getLogger("ticket-service")


class ReserveSeats:
    def __init__(
        self,
        showtimes: ShowtimeRepository,
        seats: SeatRepository,
        reservations: ReservationRepository,
        side_effects: SideEffects,
        clock: Clock,
        ids: IdGenerator,
        hold_seconds: int,
        max_seats: int,
        writer: Writer,
    ):
        self._showtimes = showtimes
        self._seats = seats
        self._reservations = reservations
        self._side_effects = side_effects
        self._clock = clock
        self._ids = ids
        self._hold_ms = hold_seconds * 1000
        self._max_seats = max_seats
        self._writer = writer

    async def execute(self, showtime_id: str, user_id: str, requested: list[Seat]) -> Reservation:
        self._validate_shape(requested)
        showtime = await self._showtimes.get(showtime_id)
        if showtime is None:
            raise ShowtimeNotFound(showtime_id)
        if not showtime.is_open:
            raise SaleNotOpen(showtime_id)
        outside = [seat for seat in requested if not showtime.contains(seat)]
        if outside:
            raise InvalidSeats("seat is outside the hall", {"seat": outside[0].as_dict(), "rows": showtime.rows, "cols": showtime.cols})

        held = self._writer.stamp(Reservation.hold(self._ids.new_id(), showtime.id, user_id, requested, showtime.price, self._clock.now_ms(), self._hold_ms))
        stored = await self._reservations.create(held)
        acquired: list[Seat] = []
        in_flight: Seat | None = None
        try:
            for seat in held.seats:
                in_flight = seat
                if not await self._acquire(showtime.id, seat, held.id):
                    in_flight = None
                    await self._roll_back(stored, acquired + [seat])
                    raise SeatsUnavailable(seat.row, seat.col)
                acquired.append(seat)
                in_flight = None
        except SeatsUnavailable:
            raise
        except Exception:
            await self._roll_back_quietly(stored, acquired + ([in_flight] if in_flight is not None else []))
            raise
        if held.is_due(self._clock.now_ms()):
            await self._roll_back(stored, acquired)
            raise SeatsUnavailable(held.seats[0].row, held.seats[0].col, "hold_expired_during_reserve")

        self._side_effects.reservation_created(held)
        return held

    async def _acquire(self, showtime_id: str, seat: Seat, reservation_id: str) -> bool:
        if await self._seats.acquire(showtime_id, seat, reservation_id):
            return True
        if await self._seats.owns(showtime_id, seat, reservation_id):
            log.warning(f"[reserve] acquire of {seat.as_dict()} reported taken but {reservation_id} holds it; continuing")
            return True
        return False

    def _validate_shape(self, requested: list[Seat]) -> None:
        if not 1 <= len(requested) <= self._max_seats:
            raise InvalidSeats(f"between 1 and {self._max_seats} seats are required", {"count": len(requested), "max": self._max_seats})
        if len(set(requested)) != len(requested):
            duplicate = next(seat for seat in requested if requested.count(seat) > 1)
            raise InvalidSeats("duplicate seat", {"seat": duplicate.as_dict()})

    async def _roll_back(self, stored: StoredReservation, attempted: list[Seat]) -> None:
        reservation = stored.reservation
        unreleased = 0
        for seat in reversed(attempted):
            try:
                await self._seats.release(reservation.showtime_id, seat, reservation.id)
            except Exception:
                unreleased += 1
                log.exception(f"[reserve] release of {seat.as_dict()} for {reservation.id} failed")
        if unreleased:
            log.warning(f"[reserve] keeping {reservation.id} with {unreleased} unconfirmed releases; the reaper will expire it")
            return
        await self._reservations.remove(stored)

    async def _roll_back_quietly(self, stored: StoredReservation, acquired: list[Seat]) -> None:
        try:
            await self._roll_back(stored, acquired)
        except Exception:
            log.exception(f"[reserve] rollback of {stored.reservation.id} failed; the reaper will expire it")
