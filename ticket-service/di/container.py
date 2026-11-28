from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from app.hazelcast import create_hazelcast_client
from app.kernel.periodic import PeriodicTask
from app.kernel.timefmt import ms_to_iso
from app.redis import single_connection_client
from app.settings import Settings
from reservation.core.interfaces.clock import Clock
from reservation.core.interfaces.event_publisher import EventPublisher
from reservation.core.interfaces.id_generator import IdGenerator
from reservation.core.interfaces.persistence_outbox import PersistenceOutbox
from reservation.core.interfaces.reservation_repository import ReservationRepository
from reservation.core.interfaces.seat_repository import SeatRepository
from reservation.core.interfaces.showtime_repository import ShowtimeRepository
from reservation.core.interfaces.task_runner import TaskRunner
from reservation.core.use_cases.cancel_reservation import CancelReservation
from reservation.core.use_cases.cas import Writer
from reservation.core.use_cases.expire_due_reservations import ExpireDueReservations
from reservation.core.use_cases.get_reservation import GetReservation
from reservation.core.use_cases.get_seat_map import GetSeatMap
from reservation.core.use_cases.purge_retained_reservations import PurgeRetainedReservations
from reservation.core.use_cases.repair_unsettled_reservations import RepairUnsettledReservations
from reservation.core.use_cases.reserve_seats import ReserveSeats
from reservation.core.use_cases.side_effects import SideEffects
from reservation.core.use_cases.transitions import Transitions
from reservation.infrastructure.hazelcast.persistence_outbox import RingbufferPersistenceOutbox
from reservation.infrastructure.hazelcast.reservation_repository import HazelcastReservationRepository
from reservation.infrastructure.hazelcast.seat_repository import HazelcastSeatRepository
from reservation.infrastructure.hazelcast.showtime_repository import HazelcastShowtimeRepository
from reservation.infrastructure.redis.event_publisher import QueuedRedisPublisher
from reservation.infrastructure.system.background_tasks import BackgroundTasks
from reservation.infrastructure.system.clock import SystemClock, UuidGenerator

REAPER_JITTER = 0.2


@dataclass
class Container:
    get_seat_map: GetSeatMap
    reserve_seats: ReserveSeats
    get_reservation: GetReservation
    cancel_reservation: CancelReservation
    expire_due_reservations: ExpireDueReservations
    repair_unsettled_reservations: RepairUnsettledReservations
    purge_retained_reservations: PurgeRetainedReservations
    extras: dict = field(default_factory=dict)


@dataclass
class Ports:
    showtimes: ShowtimeRepository
    seats: SeatRepository
    reservations: ReservationRepository
    outbox: PersistenceOutbox
    publisher: EventPublisher
    runner: TaskRunner
    clock: Clock
    ids: IdGenerator
    nonces: IdGenerator
    actor: str


def build_use_cases(ports: Ports, settings: Settings) -> Container:
    side_effects = SideEffects(ports.runner, ports.outbox, ports.publisher, ports.ids, ports.clock, ms_to_iso)
    writer = Writer(ports.actor, ports.nonces)
    transitions = Transitions(ports.reservations, ports.seats, side_effects, ports.clock, writer)
    return Container(
        get_seat_map=GetSeatMap(ports.showtimes, ports.seats),
        reserve_seats=ReserveSeats(ports.showtimes, ports.seats, ports.reservations, side_effects, ports.clock, ports.ids, settings.hold_seconds, settings.max_seats_per_reservation, writer),
        get_reservation=GetReservation(ports.reservations, transitions, ports.clock),
        cancel_reservation=CancelReservation(ports.reservations, transitions, ports.clock),
        expire_due_reservations=ExpireDueReservations(ports.reservations, transitions, ports.clock),
        repair_unsettled_reservations=RepairUnsettledReservations(ports.reservations, transitions, side_effects, ports.clock, settings.settle_grace_ms),
        purge_retained_reservations=PurgeRetainedReservations(ports.reservations, ports.clock, settings.reservation_retention_seconds),
    )


def reapers(container: Container, settings: Settings) -> list[PeriodicTask]:
    return [
        PeriodicTask("reaper-expire", settings.reaper_interval_ms, container.expire_due_reservations.execute, REAPER_JITTER),
        PeriodicTask("reaper-repair", settings.reaper_interval_ms, container.repair_unsettled_reservations.execute, REAPER_JITTER),
        PeriodicTask("reaper-purge", settings.reaper_interval_ms, container.purge_retained_reservations.execute, REAPER_JITTER),
    ]


@asynccontextmanager
async def build_container(settings: Settings, run_reapers: bool = True) -> AsyncIterator[Container]:
    client = await create_hazelcast_client(settings)
    publisher = QueuedRedisPublisher(lambda: single_connection_client(settings.redis_url), settings.event_channel, settings.max_pending_sse_tasks)
    runner = BackgroundTasks(settings.max_pending_persistence_tasks)
    try:
        ports = Ports(
            showtimes=HazelcastShowtimeRepository(await client.get_map("showtimes")),
            seats=HazelcastSeatRepository(await client.get_map("seats"), settings.near_cache_enabled),
            reservations=HazelcastReservationRepository(await client.get_map(settings.reservations_map)),
            outbox=RingbufferPersistenceOutbox(await client.get_ringbuffer(settings.persistence_ringbuffer)),
            publisher=publisher,
            runner=runner,
            clock=SystemClock(),
            ids=UuidGenerator(),
            nonces=UuidGenerator(),
            actor=f"ticket-service:{UuidGenerator().new_id()}",
        )
        container = build_use_cases(ports, settings)
        container.extras.update({"client": client, "runner": runner, "publisher": publisher})
        await publisher.start()
        tasks = reapers(container, settings) if run_reapers else []
        for task in tasks:
            task.start()
        try:
            yield container
        finally:
            for task in tasks:
                await task.stop()
            await runner.drain(settings.shutdown_drain_seconds)
            await publisher.stop(settings.shutdown_drain_seconds)
    finally:
        await client.shutdown()
        await publisher.stop(0)
