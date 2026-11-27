from datetime import datetime

from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr

from app.kernel.timefmt import to_iso
from showtime.core.entities.showtime import Showtime, ShowtimeDraft, ShowtimeView


class CreateShowtimeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: StrictStr
    hall: StrictStr
    rows: StrictInt
    cols: StrictInt
    price: StrictInt
    sale_opens_at: datetime

    def to_draft(self) -> ShowtimeDraft:
        return ShowtimeDraft(self.title, self.hall, self.rows, self.cols, self.price, self.sale_opens_at)


class RescheduleShowtimeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sale_opens_at: datetime


class ShowtimeResponse(BaseModel):
    id: str
    title: str
    hall: str
    rows: int
    cols: int
    price: int
    sale_opens_at: str
    status: str
    created_at: str
    updated_at: str

    @classmethod
    def of(cls, showtime: Showtime) -> "ShowtimeResponse":
        return cls(
            id=showtime.id,
            title=showtime.title,
            hall=showtime.hall,
            rows=showtime.rows,
            cols=showtime.cols,
            price=showtime.price,
            sale_opens_at=to_iso(showtime.sale_opens_at),
            status=showtime.status.value,
            created_at=to_iso(showtime.created_at),
            updated_at=to_iso(showtime.updated_at),
        )


class ShowtimeDetailResponse(ShowtimeResponse):
    hazelcast_status: str | None

    @classmethod
    def of_view(cls, view: ShowtimeView) -> "ShowtimeDetailResponse":
        base = ShowtimeResponse.of(view.showtime).model_dump()
        return cls(**base, hazelcast_status=view.hazelcast_status.value if view.hazelcast_status else None)
