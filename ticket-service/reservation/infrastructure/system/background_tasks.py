import asyncio
from collections.abc import Coroutine

from app.logger import logger
from reservation.core.interfaces.task_runner import TaskKind, TaskRunner


DEFAULT_MAX_PENDING = 10000


class BackgroundTasks(TaskRunner):
    def __init__(self, max_persistence: int = DEFAULT_MAX_PENDING, max_sse: int = DEFAULT_MAX_PENDING):
        self._tasks: set[asyncio.Task] = set()
        self._accepting = True
        self._caps = {TaskKind.PERSISTENCE: max_persistence, TaskKind.SSE: max_sse}
        self._pending = {kind: 0 for kind in TaskKind}
        self._dropped = {kind: 0 for kind in TaskKind}

    def spawn(self, work: Coroutine, name: str, kind: TaskKind) -> None:
        if not self._accepting:
            work.close()
            logger.error(f"[tasks] dropped '{name}': shutting down")
            return
        if self._pending[kind] >= self._caps[kind]:
            work.close()
            self._dropped[kind] += 1
            logger.error(f"[tasks] dropped '{name}': {self._pending[kind]} {kind} tasks pending (cap {self._caps[kind]}); {self._dropped[kind]} {kind} tasks dropped so far")
            return
        task = asyncio.create_task(work, name=name)
        self._tasks.add(task)
        self._pending[kind] += 1
        task.add_done_callback(lambda finished: self._finished(finished, kind))

    def pending(self) -> int:
        return len(self._tasks)

    def statistics(self) -> dict:
        return {kind.value: {"pending": self._pending[kind], "dropped": self._dropped[kind], "max_pending": self._caps[kind]} for kind in TaskKind}

    async def drain(self, timeout_s: float) -> None:
        self._accepting = False
        if self._tasks:
            await asyncio.wait(set(self._tasks), timeout=timeout_s)
        for task in set(self._tasks):
            logger.error(f"[tasks] cancelling '{task.get_name()}' after drain timeout")
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    def _finished(self, task: asyncio.Task, kind: TaskKind) -> None:
        self._tasks.discard(task)
        self._pending[kind] -= 1
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.error(f"[tasks] '{task.get_name()}' failed: {error!r}", exc_info=error)
