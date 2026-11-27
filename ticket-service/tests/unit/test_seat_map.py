import pytest

from reservation.core.entities.seat import Seat
from reservation.core.entities.showtime import ShowtimeStatus
from reservation.core.errors.errors import SaleNotOpen, ShowtimeNotFound


async def test_seat_values_map_to_states(world):
    world.open_showtime(rows=1, cols=4)
    world.seats.values[("show-1", Seat(1, 2))] = "reservation-9"
    world.seats.values[("show-1", Seat(1, 3))] = "S"
    del world.seats.values[("show-1", Seat(1, 4))]
    seat_map = await world.container.get_seat_map.execute("show-1")
    assert [(view.seat.col, view.state.value) for view in seat_map.seats] == [(1, "available"), (2, "held"), (3, "sold"), (4, "unavailable")]


async def test_seat_map_covers_every_seat_in_row_major_order(world):
    world.open_showtime(rows=3, cols=2)
    seat_map = await world.container.get_seat_map.execute("show-1")
    assert [(v.seat.row, v.seat.col) for v in seat_map.seats] == [(1, 1), (1, 2), (2, 1), (2, 2), (3, 1), (3, 2)]


async def test_unknown_showtime_is_404(world):
    with pytest.raises(ShowtimeNotFound):
        await world.container.get_seat_map.execute("nope")


async def test_loading_showtime_is_409(world):
    world.open_showtime(status=ShowtimeStatus.LOADING)
    with pytest.raises(SaleNotOpen):
        await world.container.get_seat_map.execute("show-1")
