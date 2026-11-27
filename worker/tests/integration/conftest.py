import asyncio
import os
import uuid

import asyncpg
import httpx
import pytest
from hazelcast.asyncio import HazelcastClient

from app.main import create_app
from app.settings import Settings
from di.container import build_container

ADMIN_URL = os.environ.get("POSTGRES_ADMIN_URL", "postgresql://postgres:postgres@postgres:5432/postgres")


async def _create_database() -> str:
    name = f"cinema_it_{uuid.uuid4().hex[:12]}"
    connection = await asyncpg.connect(ADMIN_URL)
    try:
        await connection.execute(f'CREATE DATABASE "{name}" OWNER cinema')
    finally:
        await connection.close()
    return name


async def _drop_database(name: str) -> None:
    connection = await asyncpg.connect(ADMIN_URL)
    try:
        await connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        await connection.close()


async def _migrate(database_url: str) -> None:
    process = await asyncio.create_subprocess_exec("alembic", "upgrade", "head", env={**os.environ, "DATABASE_URL": database_url})
    assert await process.wait() == 0


@pytest.fixture
async def database():
    name = await _create_database()
    url = f"postgresql+asyncpg://cinema:cinema@postgres:5432/{name}"
    await _migrate(url)
    yield url, f"postgresql://cinema:cinema@postgres:5432/{name}"
    await _drop_database(name)


@pytest.fixture
async def settings(database) -> Settings:
    return Settings(database_url=database[0], loader_interval_ms=200, persistence_ringbuffer=f"persistence-events-it-{uuid.uuid4().hex[:10]}")


@pytest.fixture
async def pg(database):
    connection = await asyncpg.connect(database[1])
    yield connection
    await connection.close()


@pytest.fixture
async def container(settings):
    async with build_container(settings) as built:
        yield built


@pytest.fixture
async def api(container):
    application = create_app()
    application.state.container = container
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=application), base_url="http://worker") as client:
        yield client


@pytest.fixture
async def hz(settings):
    client = await HazelcastClient.create_and_start(cluster_name=settings.hz_cluster_name, cluster_members=settings.hz_member_list, default_int_type="LONG")
    yield client
    await client.shutdown()
