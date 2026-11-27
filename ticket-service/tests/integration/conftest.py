import json
import uuid

import pytest
from hazelcast.asyncio import HazelcastClient
from hazelcast.core import HazelcastJsonValue

from app.settings import Settings
from di.container import build_container


@pytest.fixture
def settings() -> Settings:
    return Settings()


@pytest.fixture
async def raw(settings):
    client = await HazelcastClient.create_and_start(cluster_name=settings.hz_cluster_name, cluster_members=settings.hz_member_list, default_int_type="LONG")
    yield client
    await client.shutdown()


@pytest.fixture
async def replica_a(settings):
    async with build_container(settings, run_reapers=False) as container:
        yield container


@pytest.fixture
async def replica_b(settings):
    async with build_container(settings, run_reapers=False) as container:
        yield container


async def open_showtime(raw, rows: int = 4, cols: int = 5, price: int = 1000) -> str:
    showtime_id = str(uuid.uuid7())
    entry = {"id": showtime_id, "title": "IT", "hall": "H", "rows": rows, "cols": cols, "price": price, "status": "open", "opened_at": 1}
    await (await raw.get_map("showtimes")).put(showtime_id, HazelcastJsonValue(json.dumps(entry)))
    await (await raw.get_map("seats")).put_all({f"{showtime_id}:{r}-{c}": "A" for r in range(1, rows + 1) for c in range(1, cols + 1)})
    return showtime_id
