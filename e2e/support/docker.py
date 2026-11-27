import asyncio

import httpx

from support.settings import COMPOSE_PROJECT_NAME

SOCKET = "/var/run/docker.sock"


def container_name(service: str, index: int = 1) -> str:
    return f"{COMPOSE_PROJECT_NAME}-{service}-{index}"


async def _post(path: str) -> int:
    async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=SOCKET), base_url="http://docker", timeout=60) as client:
        return (await client.post(path)).status_code


async def stop(service: str, index: int = 1) -> None:
    assert await _post(f"/containers/{container_name(service, index)}/stop?t=10") in (204, 304)


async def start(service: str, index: int = 1) -> None:
    assert await _post(f"/containers/{container_name(service, index)}/start") in (204, 304)


async def run_script(*args: str) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    output, _ = await process.communicate()
    return process.returncode, output.decode()
