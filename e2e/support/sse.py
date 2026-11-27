import asyncio
import json
from dataclasses import dataclass, field

import httpx

from support.settings import BASE_URL
from support.tokens import mint_token


@dataclass
class ReceivedEvent:
    name: str
    payload: dict


@dataclass
class SseListener:
    user_id: str
    events: list[ReceivedEvent] = field(default_factory=list)
    connected: asyncio.Event = field(default_factory=asyncio.Event)
    _task: asyncio.Task | None = None
    _arrived: asyncio.Condition = field(default_factory=asyncio.Condition)

    async def start(self) -> "SseListener":
        self._task = asyncio.create_task(self._run())
        await asyncio.wait_for(self.connected.wait(), timeout=10)
        return self

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run(self) -> None:
        cookies = {"access_token": mint_token(self.user_id)}
        async with httpx.AsyncClient(base_url=BASE_URL, cookies=cookies, timeout=httpx.Timeout(10, read=None)) as client:
            async with client.stream("GET", "/sse") as response:
                response.raise_for_status()
                name = None
                async for line in response.aiter_lines():
                    if line.startswith("retry:"):
                        self.connected.set()
                    elif line.startswith("event:"):
                        name = line.removeprefix("event:").strip()
                    elif line.startswith("data:") and name is not None:
                        payload = json.loads(line.removeprefix("data:").strip())
                        async with self._arrived:
                            self.events.append(ReceivedEvent(name, payload))
                            self._arrived.notify_all()
                        name = None

    def matching(self, name: str, **data_filter) -> list[ReceivedEvent]:
        return [
            event for event in self.events
            if event.name == name and all(event.payload.get("data", {}).get(key) == value for key, value in data_filter.items())
        ]

    async def wait_for(self, name: str, timeout: float = 10, **data_filter) -> ReceivedEvent:
        async def found() -> ReceivedEvent:
            async with self._arrived:
                while True:
                    hits = self.matching(name, **data_filter)
                    if hits:
                        return hits[0]
                    await self._arrived.wait()

        return await asyncio.wait_for(found(), timeout=timeout)
