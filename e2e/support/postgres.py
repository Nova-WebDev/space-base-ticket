import asyncio
import time

import asyncpg

from support.settings import DATABASE_URL

CONSUMER = "persistence-events"


async def connect() -> asyncpg.Connection:
    return await asyncpg.connect(DATABASE_URL)


async def drained(pg: asyncpg.Connection, hz, timeout: float = 15) -> bool:
    ringbuffer = await hz.get_ringbuffer("persistence-events")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        tail = await ringbuffer.tail_sequence()
        offset = await pg.fetchval("SELECT last_sequence FROM consumer_offsets WHERE name = $1", CONSUMER)
        if tail < 0 or (offset is not None and offset >= tail):
            return True
        await asyncio.sleep(0.1)
    return False


async def violations(pg: asyncpg.Connection) -> list[dict]:
    return [dict(row) for row in await pg.fetch("SELECT id, kind, payload FROM invariant_violations ORDER BY id")]
