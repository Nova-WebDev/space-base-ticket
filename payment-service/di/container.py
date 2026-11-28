from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from app.hazelcast import create_hazelcast_client
from app.kernel.timefmt import ms_to_iso
from app.redis import single_connection_client
from app.settings import Settings
from payment.core.interfaces.clock import Clock
from payment.core.interfaces.event_publisher import EventPublisher
from payment.core.interfaces.id_generator import IdGenerator
from payment.core.interfaces.persistence_outbox import PersistenceOutbox
from payment.core.interfaces.reservation_repository import ReservationRepository
from payment.core.interfaces.seat_repository import SeatRepository
from payment.core.interfaces.task_runner import TaskRunner
from payment.core.use_cases.complete_payment import CompletePayment
from payment.core.use_cases.side_effects import SideEffects
from payment.core.use_cases.start_payment import StartPayment
from payment.core.use_cases.transitions import SeatEffects
from payment.core.use_cases.cas import Writer
from payment.infrastructure.hazelcast.persistence_outbox import RingbufferPersistenceOutbox
from payment.infrastructure.hazelcast.reservation_repository import HazelcastReservationRepository
from payment.infrastructure.hazelcast.seat_repository import HazelcastSeatRepository
from payment.infrastructure.redis.event_publisher import QueuedRedisPublisher
from payment.infrastructure.system.background_tasks import BackgroundTasks
from payment.infrastructure.system.clock import SystemClock, UuidGenerator


@dataclass
class Container:
    start_payment: StartPayment
    complete_payment: CompletePayment
    extras: dict = field(default_factory=dict)


@dataclass
class Ports:
    reservations: ReservationRepository
    seats: SeatRepository
    outbox: PersistenceOutbox
    publisher: EventPublisher
    runner: TaskRunner
    clock: Clock
    ids: IdGenerator
    nonces: IdGenerator
    actor: str


def build_use_cases(ports: Ports, settings: Settings) -> Container:
    side_effects = SideEffects(ports.runner, ports.outbox, ports.publisher, ports.ids, ports.clock, ms_to_iso)
    seat_effects = SeatEffects(ports.reservations, ports.seats, Writer(ports.actor, ports.nonces))
    return Container(
        start_payment=StartPayment(ports.reservations, seat_effects, side_effects, ports.clock, settings.payment_extension_seconds),
        complete_payment=CompletePayment(ports.reservations, seat_effects, side_effects, ports.clock),
    )


@asynccontextmanager
async def build_container(settings: Settings) -> AsyncIterator[Container]:
    client = await create_hazelcast_client(settings)
    publisher = QueuedRedisPublisher(lambda: single_connection_client(settings.redis_url), settings.event_channel, settings.max_pending_sse_tasks)
    runner = BackgroundTasks(settings.max_pending_persistence_tasks)
    try:
        ports = Ports(
            reservations=HazelcastReservationRepository(await client.get_map(settings.reservations_map)),
            seats=HazelcastSeatRepository(await client.get_map("seats")),
            outbox=RingbufferPersistenceOutbox(await client.get_ringbuffer(settings.persistence_ringbuffer)),
            publisher=publisher,
            runner=runner,
            clock=SystemClock(),
            ids=UuidGenerator(),
            nonces=UuidGenerator(),
            actor=f"payment-service:{UuidGenerator().new_id()}",
        )
        container = build_use_cases(ports, settings)
        container.extras.update({"client": client, "runner": runner, "publisher": publisher})
        await publisher.start()
        try:
            yield container
        finally:
            await runner.drain(settings.shutdown_drain_seconds)
            await publisher.stop(settings.shutdown_drain_seconds)
    finally:
        await client.shutdown()
        await publisher.stop(0)
