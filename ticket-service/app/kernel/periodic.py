import asyncio
import random
from collections.abc import Awaitable, Callable

from app.logger import logger


class PeriodicTask:
    def __init__(self, name: str, interval_ms: int, action: Callable[[], Awaitable[object]], jitter_ratio: float = 0.0):
        self._name = name
        self._interval_s = interval_ms / 1000
        self._action = action
        self._jitter_ratio = jitter_ratio
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=self._name)

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None

    async def _run(self) -> None:
        while True:
            try:
                await self._action()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(f"[{self._name}] iteration failed")
            await asyncio.sleep(self._interval_s * (1 + random.uniform(0, self._jitter_ratio)))
