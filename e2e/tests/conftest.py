import httpx
import pytest
from hazelcast.asyncio import HazelcastClient

from support.postgres import connect, drained, violations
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


@pytest.fixture(scope="session")
async def pg():
    connection = await connect()
    yield connection
    await connection.close()


@pytest.fixture(autouse=True)
async def no_invariant_violations(request, hz, pg):
    yield
    assert await drained(pg, hz), "persistence consumer did not catch up with the ringbuffer"
    assert await violations(pg) == [], f"invariant_violations is not empty after {request.node.name}"
