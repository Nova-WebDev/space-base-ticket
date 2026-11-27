import asyncio
from collections.abc import Awaitable, Callable

from app.logger import logger

RESTART_DELAY_S = 1.0


class SupervisedTask:
    def __init__(self, name: str, run: Callable[[], Awaitable[None]]):
        self._name = name
        self._run = run
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._supervise(), name=self._name)

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None

    async def _supervise(self) -> None:
        while True:
            try:
                await self._run()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(f"[{self._name}] crashed; restarting in {RESTART_DELAY_S}s")
            await asyncio.sleep(RESTART_DELAY_S)
