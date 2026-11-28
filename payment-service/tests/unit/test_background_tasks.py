import asyncio

from payment.infrastructure.system.background_tasks import BackgroundTasks


async def test_background_tasks_drop_new_work_at_the_cap_without_blocking():
    tasks = BackgroundTasks(max_pending=2)
    gate = asyncio.Event()
    ran = []

    async def stuck(index):
        await gate.wait()
        ran.append(index)

    for index in range(5):
        tasks.spawn(stuck(index), f"stuck {index}")
    assert tasks.statistics() == {"pending": 2, "dropped": 3, "max_pending": 2}
    gate.set()
    await tasks.drain(1.0)
    assert sorted(ran) == [0, 1]
    assert tasks.statistics()["pending"] == 0


async def test_finished_work_frees_room_under_the_cap():
    tasks = BackgroundTasks(max_pending=1)

    async def quick():
        return None

    tasks.spawn(quick(), "first")
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    tasks.spawn(quick(), "second")
    assert tasks.statistics()["dropped"] == 0
    await tasks.drain(1.0)
