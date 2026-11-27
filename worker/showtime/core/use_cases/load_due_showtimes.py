import logging
from dataclasses import dataclass, field

from app.kernel.clock import Clock
from showtime.core.entities.showtime import Showtime, ShowtimeEntry, SpaceStatus
from showtime.core.errors.errors import LoaderConflict
from showtime.core.interfaces.showtime_repository import ShowtimeRepository
from showtime.core.interfaces.showtime_space import ShowtimeSpace

log = logging.getLogger("worker")


@dataclass
class LoaderReport:
    lock_acquired: bool = False
    opened: list[str] = field(default_factory=list)
    repaired: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


class LoadDueShowtimes:
    def __init__(self, repository: ShowtimeRepository, space: ShowtimeSpace, clock: Clock):
        self._repository = repository
        self._space = space
        self._clock = clock

    async def execute(self) -> LoaderReport:
        report = LoaderReport()
        async with self._repository.loader_lock() as acquired:
            report.lock_acquired = acquired
            if not acquired:
                return report
            for showtime in await self._repository.find_due(self._clock.now()):
                try:
                    await self._load(showtime, report)
                except Exception:
                    log.exception(f"[loader] loading showtime {showtime.id} failed; it will be retried")
                    report.failed.append(showtime.id)
        return report

    async def _load(self, showtime: Showtime, report: LoaderReport) -> None:
        stored = await self._space.get(showtime.id)
        if stored is not None and stored.entry.status is SpaceStatus.OPEN:
            await self._repository.mark_open(showtime.id, self._clock.now())
            report.repaired.append(showtime.id)
            return
        if not await self._repository.claim_loading(showtime.id, self._clock.now()):
            report.skipped.append(showtime.id)
            return
        await self._space.put_loading(ShowtimeEntry.loading(showtime))
        await self._space.fill_seats(showtime.id, showtime.rows, showtime.cols)
        loading = await self._space.get(showtime.id)
        if loading is None or loading.entry.status is not SpaceStatus.LOADING:
            raise LoaderConflict(f"showtime {showtime.id} changed while loading")
        if not await self._space.open(loading, loading.entry.opened(self._clock.now_ms())):
            raise LoaderConflict(f"showtime {showtime.id} changed before it could open")
        await self._repository.mark_open(showtime.id, self._clock.now())
        report.opened.append(showtime.id)
