import asyncio
from collections.abc import Coroutine

from app.logger import logger
from reservation.core.interfaces.task_runner import TaskRunner


class BackgroundTasks(TaskRunner):
    def __init__(self):
        self._tasks: set[asyncio.Task] = set()
        self._accepting = True

    def spawn(self, work: Coroutine, name: str) -> None:
        if not self._accepting:
            work.close()
            logger.error(f"[tasks] dropped '{name}': shutting down")
            return
        task = asyncio.create_task(work, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._finished)

    def pending(self) -> int:
        return len(self._tasks)

    async def drain(self, timeout_s: float) -> None:
        self._accepting = False
        if self._tasks:
            await asyncio.wait(set(self._tasks), timeout=timeout_s)
        for task in set(self._tasks):
            logger.error(f"[tasks] cancelling '{task.get_name()}' after drain timeout")
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    def _finished(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.error(f"[tasks] '{task.get_name()}' failed: {error!r}", exc_info=error)
