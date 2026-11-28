import asyncio

from payment.core.interfaces.task_runner import TaskKind
from payment.infrastructure.system.background_tasks import BackgroundTasks


async def test_persistence_cap_drops_new_persistence_work_only():
    tasks = BackgroundTasks(max_persistence=2, max_sse=3)
    gate = asyncio.Event()
    ran = []

    async def stuck(index):
        await gate.wait()
        ran.append(index)

    for index in range(5):
        tasks.spawn(stuck(index), f"persist {index}", TaskKind.PERSISTENCE)
    tasks.spawn(stuck(99), "sse 99", TaskKind.SSE)
    stats = tasks.statistics()
    assert stats["persistence"] == {"pending": 2, "dropped": 3, "max_pending": 2}
    assert stats["sse"] == {"pending": 1, "dropped": 0, "max_pending": 3}
    gate.set()
    await tasks.drain(1.0)
    assert sorted(ran) == [0, 1, 99]


async def test_finished_work_frees_room_under_its_cap():
    tasks = BackgroundTasks(max_persistence=1, max_sse=1)

    async def quick():
        return None

    tasks.spawn(quick(), "first", TaskKind.SSE)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    tasks.spawn(quick(), "second", TaskKind.SSE)
    assert tasks.statistics()["sse"]["dropped"] == 0
    await tasks.drain(1.0)
