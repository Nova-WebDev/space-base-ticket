from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from app.db import create_engine
from app.hazelcast import create_hazelcast_client
from app.kernel.clock import Clock, SystemClock
from app.kernel.ids import IdGenerator, UuidGenerator
from app.kernel.periodic import PeriodicTask
from app.kernel.supervised import SupervisedTask
from persistence.core.use_cases.consume_persistence_events import ConsumePersistenceEvents
from persistence.infrastructure.data.postgres_store import PostgresPersistenceStore
from persistence.infrastructure.hazelcast.ringbuffer_source import IDLE_ERRORS, AsyncioSleeper, RingbufferEventSource
from app.settings import Settings
from showtime.core.interfaces.showtime_repository import ShowtimeRepository
from showtime.core.interfaces.showtime_space import ShowtimeSpace
from showtime.core.use_cases.create_showtime import CreateShowtime
from showtime.core.use_cases.get_showtime import GetShowtime
from showtime.core.use_cases.load_due_showtimes import LoadDueShowtimes
from showtime.core.use_cases.reschedule_showtime import RescheduleShowtime
from showtime.infrastructure.data.showtime_repository import PostgresShowtimeRepository
from showtime.infrastructure.hazelcast.showtime_space import HazelcastShowtimeSpace


@dataclass
class Container:
    create_showtime: CreateShowtime
    get_showtime: GetShowtime
    reschedule_showtime: RescheduleShowtime
    load_due_showtimes: LoadDueShowtimes
    consumer: ConsumePersistenceEvents | None = None


def build_use_cases(repository: ShowtimeRepository, space: ShowtimeSpace, clock: Clock, ids: IdGenerator) -> Container:
    return Container(
        create_showtime=CreateShowtime(repository, clock, ids),
        get_showtime=GetShowtime(repository, space),
        reschedule_showtime=RescheduleShowtime(repository, clock),
        load_due_showtimes=LoadDueShowtimes(repository, space, clock),
    )


@asynccontextmanager
async def build_container(settings: Settings) -> AsyncIterator[Container]:
    engine = create_engine(settings.database_url)
    client = await create_hazelcast_client(settings)
    try:
        space = HazelcastShowtimeSpace(await client.get_map("showtimes"), await client.get_map("seats"))
        container = build_use_cases(PostgresShowtimeRepository(engine), space, SystemClock(), UuidGenerator())
        container.consumer = ConsumePersistenceEvents(
            RingbufferEventSource(await client.get_ringbuffer(settings.persistence_ringbuffer)),
            PostgresPersistenceStore(engine),
            AsyncioSleeper(),
            settings.consumer_name,
            settings.persist_batch_max,
            IDLE_ERRORS,
        )
        loader = PeriodicTask("loader", settings.loader_interval_ms, container.load_due_showtimes.execute)
        consumer = SupervisedTask("persistence-consumer", container.consumer.run_forever)
        loader.start()
        consumer.start()
        try:
            yield container
        finally:
            await consumer.stop()
            await loader.stop()
    finally:
        await client.shutdown()
        await engine.dispose()
