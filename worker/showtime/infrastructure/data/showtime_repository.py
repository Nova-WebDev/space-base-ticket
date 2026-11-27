from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime

from sqlalchemy import func, insert, select, text, update
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncEngine

from showtime.core.entities.showtime import Showtime, ShowtimeStatus
from showtime.core.interfaces.showtime_repository import ShowtimeRepository
from showtime.infrastructure.data.tables import showtimes

LOADER_LOCK_KEY = 7_311_001

PENDING_STATUSES = (ShowtimeStatus.SCHEDULED.value, ShowtimeStatus.LOADING.value)


class PostgresShowtimeRepository(ShowtimeRepository):
    def __init__(self, engine: AsyncEngine):
        self._engine = engine

    async def add(self, showtime: Showtime) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(insert(showtimes).values(**_to_row(showtime)))

    async def get(self, showtime_id: str) -> Showtime | None:
        async with self._engine.connect() as connection:
            row = (await connection.execute(select(showtimes).where(showtimes.c.id == showtime_id))).first()
        return _to_showtime(row) if row else None

    async def reschedule(self, showtime_id: str, sale_opens_at: datetime, now: datetime) -> Showtime | None:
        statement = (
            update(showtimes)
            .where(showtimes.c.id == showtime_id, showtimes.c.status == ShowtimeStatus.SCHEDULED.value)
            .values(sale_opens_at=sale_opens_at, updated_at=now)
            .returning(*showtimes.c)
        )
        async with self._engine.begin() as connection:
            row = (await connection.execute(statement)).first()
        return _to_showtime(row) if row else None

    async def find_due(self, now: datetime) -> list[Showtime]:
        statement = (
            select(showtimes)
            .where(showtimes.c.status.in_(PENDING_STATUSES), showtimes.c.sale_opens_at <= now)
            .order_by(showtimes.c.sale_opens_at)
        )
        async with self._engine.connect() as connection:
            rows = (await connection.execute(statement)).all()
        return [_to_showtime(row) for row in rows]

    async def claim_loading(self, showtime_id: str, now: datetime) -> bool:
        statement = (
            update(showtimes)
            .where(
                showtimes.c.id == showtime_id,
                showtimes.c.status.in_(PENDING_STATUSES),
                showtimes.c.sale_opens_at <= now,
            )
            .values(status=ShowtimeStatus.LOADING.value, updated_at=now)
            .returning(showtimes.c.id)
        )
        async with self._engine.begin() as connection:
            return (await connection.execute(statement)).first() is not None

    async def mark_open(self, showtime_id: str, now: datetime) -> None:
        statement = (
            update(showtimes)
            .where(showtimes.c.id == showtime_id, showtimes.c.status != ShowtimeStatus.OPEN.value)
            .values(status=ShowtimeStatus.OPEN.value, updated_at=now)
        )
        async with self._engine.begin() as connection:
            await connection.execute(statement)

    @asynccontextmanager
    async def loader_lock(self) -> AsyncIterator[bool]:
        async with self._engine.connect() as connection:
            acquired = bool((await connection.execute(select(func.pg_try_advisory_lock(LOADER_LOCK_KEY)))).scalar())
            await connection.commit()
            try:
                yield acquired
            finally:
                if acquired:
                    await connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOADER_LOCK_KEY})
                    await connection.commit()


def _to_row(showtime: Showtime) -> dict:
    return {
        "id": showtime.id,
        "title": showtime.title,
        "hall": showtime.hall,
        "rows": showtime.rows,
        "cols": showtime.cols,
        "price": showtime.price,
        "sale_opens_at": showtime.sale_opens_at,
        "status": showtime.status.value,
        "created_at": showtime.created_at,
        "updated_at": showtime.updated_at,
    }


def _to_showtime(row: Row) -> Showtime:
    return Showtime(
        id=str(row.id),
        title=row.title,
        hall=row.hall,
        rows=row.rows,
        cols=row.cols,
        price=row.price,
        sale_opens_at=row.sale_opens_at,
        status=ShowtimeStatus(row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
