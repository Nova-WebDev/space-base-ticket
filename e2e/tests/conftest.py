import httpx
import pytest
from hazelcast.asyncio import HazelcastClient

from support.settings import BASE_URL, HZ_CLUSTER_NAME, HZ_MEMBERS


@pytest.fixture(scope="session")
async def hz():
    client = await HazelcastClient.create_and_start(cluster_name=HZ_CLUSTER_NAME, cluster_members=HZ_MEMBERS, default_int_type="LONG")
    yield client
    await client.shutdown()


@pytest.fixture(scope="session")
async def http():
    limits = httpx.Limits(max_connections=1000, max_keepalive_connections=200)
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30, limits=limits) as client:
        yield client
