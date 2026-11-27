import json

from hazelcast.core import HazelcastJsonValue
from hazelcast.internal.asyncio_proxy.map import Map

from showtime.core.entities.showtime import ShowtimeEntry, SpaceStatus, StoredShowtimeEntry
from showtime.core.interfaces.showtime_space import ShowtimeSpace
from showtime.infrastructure.hazelcast.keys import seat_keys

AVAILABLE = "A"
PUT_ALL_CHUNK = 1000


class HazelcastShowtimeSpace(ShowtimeSpace):
    def __init__(self, showtimes: Map, seats: Map):
        self._showtimes = showtimes
        self._seats = seats

    async def get(self, showtime_id: str) -> StoredShowtimeEntry | None:
        value = await self._showtimes.get(showtime_id)
        if value is None:
            return None
        return StoredShowtimeEntry(decode_entry(value.loads()), value)

    async def put_loading(self, entry: ShowtimeEntry) -> None:
        await self._showtimes.set(entry.id, encode_entry(entry))

    async def fill_seats(self, showtime_id: str, rows: int, cols: int) -> None:
        keys = seat_keys(showtime_id, rows, cols)
        for start in range(0, len(keys), PUT_ALL_CHUNK):
            await self._seats.put_all({key: AVAILABLE for key in keys[start:start + PUT_ALL_CHUNK]})

    async def open(self, loading: StoredShowtimeEntry, opened: ShowtimeEntry) -> bool:
        return await self._showtimes.replace_if_same(opened.id, loading.token, encode_entry(opened))


def encode_entry(entry: ShowtimeEntry) -> HazelcastJsonValue:
    return HazelcastJsonValue(json.dumps({
        "id": entry.id,
        "title": entry.title,
        "hall": entry.hall,
        "rows": entry.rows,
        "cols": entry.cols,
        "price": entry.price,
        "status": entry.status.value,
        "opened_at": entry.opened_at,
    }, separators=(",", ":")))


def decode_entry(raw: dict) -> ShowtimeEntry:
    return ShowtimeEntry(
        id=raw["id"],
        title=raw["title"],
        hall=raw["hall"],
        rows=raw["rows"],
        cols=raw["cols"],
        price=raw["price"],
        status=SpaceStatus(raw["status"]),
        opened_at=raw.get("opened_at"),
    )
