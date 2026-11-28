from datetime import UTC, datetime

from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.logger import logger
from persistence.core.entities.events import ApplyReport, PaymentSnapshot, PersistenceEvent, ReservationSnapshot, UnreadableItem
from persistence.core.interfaces.persistence_store import PersistenceStore
from showtime.infrastructure.data.tables import consumer_offsets, invariant_violations, payments, reservations, sold_seats

NO_OFFSET = -1


def _moment(epoch_ms: int) -> datetime:
    return datetime.fromtimestamp(epoch_ms / 1000, UTC)


class PostgresPersistenceStore(PersistenceStore):
    def __init__(self, engine: AsyncEngine):
        self._engine = engine

    async def load_offset(self, consumer: str) -> int:
        async with self._engine.connect() as connection:
            value = (await connection.execute(select(consumer_offsets.c.last_sequence).where(consumer_offsets.c.name == consumer))).scalar()
        return NO_OFFSET if value is None else int(value)

    async def apply(self, consumer: str, events: list[PersistenceEvent], unreadable: list[UnreadableItem], last_sequence: int, reset_offset: bool = False) -> ApplyReport:
        double_sales: list[dict] = []
        violations = 0
        async with self._engine.begin() as connection:
            for item in unreadable:
                await self._violation(connection, "malformed_event", {"sequence": item.sequence, "raw": item.raw[:2000], "error": item.error})
                violations += 1
            for event in events:
                try:
                    async with connection.begin_nested():
                        await self._upsert_reservation(connection, event.reservation)
                        if event.reservation.is_sold:
                            double_sales.extend(await self._sold_seats(connection, event))
                        for payment in event.reservation.payments:
                            violations += await self._payment(connection, event, payment)
                except IntegrityError as error:
                    logger.error(f"[consumer] event {event.event_id} (sequence {event.sequence}) cannot be applied: {error.orig!r}")
                    await self._violation(connection, "unapplicable_event", {"sequence": event.sequence, "event_id": event.event_id, "reservation_id": event.reservation.id, "error": str(error.orig)[:2000]})
                    violations += 1
            offset = pg_insert(consumer_offsets).values(name=consumer, last_sequence=last_sequence)
            await connection.execute(offset.on_conflict_do_update(
                index_elements=[consumer_offsets.c.name],
                set_={"last_sequence": offset.excluded.last_sequence},
                where=None if reset_offset else consumer_offsets.c.last_sequence < offset.excluded.last_sequence,
            ))
        return ApplyReport(applied=len(events), double_sales=double_sales, violations=violations + len(double_sales))

    async def _upsert_reservation(self, connection: AsyncConnection, snapshot: ReservationSnapshot) -> None:
        values = {
            "id": snapshot.id,
            "showtime_id": snapshot.showtime_id,
            "user_id": snapshot.user_id,
            "seats": [list(seat) for seat in snapshot.seats],
            "amount": snapshot.amount,
            "status": snapshot.status,
            "expires_at": _moment(snapshot.expires_at),
            "version": snapshot.version,
            "created_at": _moment(snapshot.created_at),
            "updated_at": _moment(snapshot.updated_at),
        }
        statement = pg_insert(reservations).values(**values)
        await connection.execute(statement.on_conflict_do_update(
            index_elements=[reservations.c.id],
            set_={column: statement.excluded[column] for column in values if column != "id"},
            where=reservations.c.version < statement.excluded.version,
        ))

    async def _sold_seats(self, connection: AsyncConnection, event: PersistenceEvent) -> list[dict]:
        snapshot = event.reservation
        found = []
        for row, col in snapshot.seats:
            statement = pg_insert(sold_seats).values(showtime_id=snapshot.showtime_id, row=row, col=col, reservation_id=snapshot.id, sold_at=_moment(snapshot.updated_at))
            inserted = (await connection.execute(statement.on_conflict_do_nothing().returning(sold_seats.c.reservation_id))).first()
            if inserted is not None:
                continue
            existing = (await connection.execute(select(sold_seats.c.reservation_id).where(
                sold_seats.c.showtime_id == snapshot.showtime_id, sold_seats.c.row == row, sold_seats.c.col == col,
            ))).scalar()
            if str(existing) != snapshot.id:
                double_sale = {"showtime_id": snapshot.showtime_id, "row": row, "col": col, "sold_to": str(existing), "also_sold_to": snapshot.id, "sequence": event.sequence}
                await self._violation(connection, "double_sale", double_sale)
                found.append(double_sale)
        return found

    async def _payment(self, connection: AsyncConnection, event: PersistenceEvent, payment: PaymentSnapshot) -> int:
        snapshot = event.reservation
        statement = pg_insert(payments).values(
            payment_ref=payment.ref, reservation_id=snapshot.id, result=payment.result, reason=payment.reason, amount=snapshot.amount, created_at=_moment(payment.recorded_at),
        )
        if (await connection.execute(statement.on_conflict_do_nothing().returning(payments.c.payment_ref))).first() is not None:
            return 0
        existing = (await connection.execute(select(payments.c.reservation_id, payments.c.result, payments.c.reason).where(payments.c.payment_ref == payment.ref))).first()
        stored = (str(existing.reservation_id), existing.result, existing.reason)
        incoming = (snapshot.id, payment.result, payment.reason)
        if stored != incoming:
            await self._violation(connection, "payment_conflict", {"payment_ref": payment.ref, "stored": list(stored), "incoming": list(incoming), "sequence": event.sequence})
            return 1
        return 0

    async def _violation(self, connection: AsyncConnection, kind: str, payload: dict) -> None:
        await connection.execute(insert(invariant_violations).values(kind=kind, payload=payload, created_at=datetime.now(UTC)))
