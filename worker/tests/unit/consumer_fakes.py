import asyncio
import json

from persistence.core.entities.events import ApplyReport, PersistenceEvent, ReadBatch, UnreadableItem
from persistence.core.interfaces.event_source import EventSource
from persistence.core.interfaces.persistence_store import PersistenceStore
from persistence.core.interfaces.sleeper import Sleeper


def item(reservation_id: str = "r1", version: int = 1, status: str = "held", seats=((1, 1),), payments=(), event_type: str | None = None, showtime: str = "s1") -> str:
    event_type = event_type or {"held": "reservation.created", "paying": "reservation.payment_started", "sold": "reservation.sold", "expired": "reservation.expired", "cancelled": "reservation.cancelled"}[status]
    return json.dumps({
        "event_id": f"e-{reservation_id}-{version}",
        "type": event_type,
        "occurred_at": 1_764_230_400_000 + version,
        "reservation": {
            "id": reservation_id, "showtime_id": showtime, "user_id": "u", "seats": [list(seat) for seat in seats], "amount": 10 * len(seats),
            "status": status, "expires_at": 1_764_230_700_000, "settled": False, "payments": list(payments), "version": version,
            "created_at": 1_764_230_400_000, "updated_at": 1_764_230_400_000 + version, "actor": "ticket-service:t1", "nonce": f"n-{version}",
        },
    })


class FakeStore(PersistenceStore):
    def __init__(self):
        self.offsets: dict[str, int] = {}
        self.reservations: dict[str, dict] = {}
        self.sold: dict[tuple[str, int, int], str] = {}
        self.payments: dict[str, tuple[str, str, str | None]] = {}
        self.violations: list[tuple[str, dict]] = []
        self.failures_left = 0
        self.apply_calls = 0

    async def load_offset(self, consumer: str) -> int:
        return self.offsets.get(consumer, -1)

    async def apply(self, consumer: str, events: list[PersistenceEvent], unreadable: list[UnreadableItem], last_sequence: int, reset_offset: bool = False) -> ApplyReport:
        self.apply_calls += 1
        if self.failures_left:
            self.failures_left -= 1
            raise ConnectionError("postgres unavailable")
        double_sales = []
        violations = [("malformed_event", {"sequence": u.sequence}) for u in unreadable]
        for event in events:
            snapshot = event.reservation
            stored = self.reservations.get(snapshot.id)
            if stored is None or stored["version"] < snapshot.version:
                self.reservations[snapshot.id] = {"status": snapshot.status, "version": snapshot.version}
            if snapshot.is_sold:
                for row, col in snapshot.seats:
                    key = (snapshot.showtime_id, row, col)
                    owner = self.sold.setdefault(key, snapshot.id)
                    if owner != snapshot.id:
                        double = {"showtime_id": snapshot.showtime_id, "row": row, "col": col, "sold_to": owner, "also_sold_to": snapshot.id}
                        double_sales.append(double)
                        violations.append(("double_sale", double))
            for payment in snapshot.payments:
                incoming = (snapshot.id, payment.result, payment.reason)
                existing = self.payments.setdefault(payment.ref, incoming)
                if existing != incoming:
                    violations.append(("payment_conflict", {"payment_ref": payment.ref}))
        self.violations.extend(violations)
        self.offsets[consumer] = last_sequence if reset_offset else max(self.offsets.get(consumer, -1), last_sequence)
        return ApplyReport(len(events), double_sales, len(violations))


class FakeSource(EventSource):
    def __init__(self, items: list[str], head: int = 0):
        self.items = items
        self.head = head
        self.reads: list[int] = []

    async def read(self, from_sequence: int, max_count: int) -> ReadBatch:
        self.reads.append(from_sequence)
        start = max(from_sequence, self.head)
        if start >= len(self.items):
            raise asyncio.CancelledError()
        return ReadBatch([(sequence, self.items[sequence]) for sequence in range(start, min(len(self.items), start + max_count))])


class FakeSleeper(Sleeper):
    def __init__(self, on_sleep=None):
        self.delays: list[float] = []
        self.on_sleep = on_sleep

    async def sleep(self, seconds: float) -> None:
        self.delays.append(seconds)
        if self.on_sleep is not None:
            self.on_sleep()
