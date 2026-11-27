from sqlalchemy import BigInteger, Column, DateTime, Integer, MetaData, SmallInteger, Table, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID

metadata = MetaData()

showtimes = Table(
    "showtimes",
    metadata,
    Column("id", UUID(as_uuid=False), primary_key=True),
    Column("title", Text, nullable=False),
    Column("hall", Text, nullable=False),
    Column("rows", SmallInteger, nullable=False),
    Column("cols", SmallInteger, nullable=False),
    Column("price", BigInteger, nullable=False),
    Column("sale_opens_at", DateTime(timezone=True), nullable=False),
    Column("status", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

reservations = Table(
    "reservations",
    metadata,
    Column("id", UUID(as_uuid=False), primary_key=True),
    Column("showtime_id", UUID(as_uuid=False), nullable=False),
    Column("user_id", Text, nullable=False),
    Column("seats", JSONB, nullable=False),
    Column("amount", BigInteger, nullable=False),
    Column("status", Text, nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("version", Integer, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

sold_seats = Table(
    "sold_seats",
    metadata,
    Column("showtime_id", UUID(as_uuid=False), primary_key=True),
    Column("row", SmallInteger, primary_key=True),
    Column("col", SmallInteger, primary_key=True),
    Column("reservation_id", UUID(as_uuid=False), nullable=False),
    Column("sold_at", DateTime(timezone=True), nullable=False),
)

payments = Table(
    "payments",
    metadata,
    Column("reservation_id", UUID(as_uuid=False), primary_key=True),
    Column("payment_ref", Text, nullable=False),
    Column("result", Text, nullable=False),
    Column("reason", Text, nullable=True),
    Column("amount", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

consumer_offsets = Table(
    "consumer_offsets",
    metadata,
    Column("name", Text, primary_key=True),
    Column("last_sequence", BigInteger, nullable=False),
)

invariant_violations = Table(
    "invariant_violations",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("kind", Text, nullable=False),
    Column("payload", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)
