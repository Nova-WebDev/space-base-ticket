import asyncio
import os
import sys
import time

import asyncpg
from hazelcast.asyncio import HazelcastClient

INTERVAL_S = 0.5
DRAIN_LIMIT_S = 180


async def main(out_path: str, done_marker: str) -> None:
    pg = await asyncpg.connect(os.environ.get("DATABASE_URL", "postgresql://cinema:cinema@postgres:5432/cinema"))
    hz = await HazelcastClient.create_and_start(
        cluster_name=os.environ.get("HZ_CLUSTER_NAME", "cinema"),
        cluster_members=os.environ.get("HZ_MEMBERS", "hz1:5701,hz2:5701,hz3:5701").split(","),
        default_int_type="LONG",
    )
    ringbuffer = await hz.get_ringbuffer(os.environ.get("PERSISTENCE_RINGBUFFER", "persistence-events"))
    started = time.monotonic()
    finished_at = None
    with open(out_path, "w") as out:
        out.write("t_s,phase,tail,offset,lag\n")
        while True:
            tail = await ringbuffer.tail_sequence()
            offset = await pg.fetchval("SELECT last_sequence FROM consumer_offsets WHERE name = 'persistence-events'")
            offset = -1 if offset is None else offset
            lag = tail - offset
            now = time.monotonic() - started
            if finished_at is None and os.path.exists(done_marker):
                finished_at = now
            phase = "load" if finished_at is None else "drain"
            out.write(f"{now:.2f},{phase},{tail},{offset},{lag}\n")
            out.flush()
            if finished_at is not None and (lag <= 0 or now - finished_at > DRAIN_LIMIT_S):
                break
            await asyncio.sleep(INTERVAL_S)
    await hz.shutdown()
    await pg.close()


asyncio.run(main(sys.argv[1], sys.argv[2]))
