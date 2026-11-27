from fastapi import APIRouter, Depends

from app.validation import route_with_validation_error
from di.container import Container
from di.dependencies import get_container
from schemas.showtime import CreateShowtimeRequest, RescheduleShowtimeRequest, ShowtimeDetailResponse, ShowtimeResponse
from showtime.core.errors.errors import InvalidShowtime

router = APIRouter(prefix="/api/admin", route_class=route_with_validation_error(InvalidShowtime, "showtime is invalid"))


@router.post("/showtimes", status_code=201, response_model=ShowtimeResponse)
async def create_showtime(body: CreateShowtimeRequest, container: Container = Depends(get_container)) -> ShowtimeResponse:
    return ShowtimeResponse.of(await container.create_showtime.execute(body.to_draft()))


@router.get("/showtimes/{showtime_id}", response_model=ShowtimeDetailResponse)
async def get_showtime(showtime_id: str, container: Container = Depends(get_container)) -> ShowtimeDetailResponse:
    return ShowtimeDetailResponse.of_view(await container.get_showtime.execute(showtime_id))


@router.patch("/showtimes/{showtime_id}", response_model=ShowtimeResponse)
async def reschedule_showtime(showtime_id: str, body: RescheduleShowtimeRequest, container: Container = Depends(get_container)) -> ShowtimeResponse:
    return ShowtimeResponse.of(await container.reschedule_showtime.execute(showtime_id, body.sale_opens_at))
