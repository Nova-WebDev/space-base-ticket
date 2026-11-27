import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "showtimes",
        sa.Column("id", UUID(as_uuid=False), primary_key=True),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("hall", sa.Text, nullable=False),
        sa.Column("rows", sa.SmallInteger, nullable=False),
        sa.Column("cols", sa.SmallInteger, nullable=False),
        sa.Column("price", sa.BigInteger, nullable=False),
        sa.Column("sale_opens_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('scheduled', 'loading', 'open')", name="showtimes_status_check"),
        sa.CheckConstraint("rows BETWEEN 1 AND 50 AND cols BETWEEN 1 AND 50", name="showtimes_dimensions_check"),
        sa.CheckConstraint("price > 0", name="showtimes_price_check"),
    )
    op.create_index("showtimes_due_idx", "showtimes", ["status", "sale_opens_at"])

    op.create_table(
        "reservations",
        sa.Column("id", UUID(as_uuid=False), primary_key=True),
        sa.Column("showtime_id", UUID(as_uuid=False), sa.ForeignKey("showtimes.id"), nullable=False),
        sa.Column("user_id", sa.Text, nullable=False),
        sa.Column("seats", JSONB, nullable=False),
        sa.Column("amount", sa.BigInteger, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('held', 'paying', 'sold', 'expired', 'cancelled')", name="reservations_status_check"),
    )
    op.create_index("reservations_showtime_idx", "reservations", ["showtime_id"])

    op.create_table(
        "sold_seats",
        sa.Column("showtime_id", UUID(as_uuid=False), sa.ForeignKey("showtimes.id"), nullable=False),
        sa.Column("row", sa.SmallInteger, nullable=False),
        sa.Column("col", sa.SmallInteger, nullable=False),
        sa.Column("reservation_id", UUID(as_uuid=False), sa.ForeignKey("reservations.id"), nullable=False),
        sa.Column("sold_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("showtime_id", "row", "col", name="sold_seats_pkey"),
    )

    op.create_table(
        "payments",
        sa.Column("reservation_id", UUID(as_uuid=False), sa.ForeignKey("reservations.id"), primary_key=True),
        sa.Column("payment_ref", sa.Text, nullable=False),
        sa.Column("result", sa.Text, nullable=False),
        sa.Column("reason", sa.Text, nullable=True),
        sa.Column("amount", sa.BigInteger, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("result IN ('paid', 'refunded')", name="payments_result_check"),
    )

    op.create_table(
        "consumer_offsets",
        sa.Column("name", sa.Text, primary_key=True),
        sa.Column("last_sequence", sa.BigInteger, nullable=False),
    )

    op.create_table(
        "invariant_violations",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("invariant_violations")
    op.drop_table("consumer_offsets")
    op.drop_table("payments")
    op.drop_table("sold_seats")
    op.drop_table("reservations")
    op.drop_index("showtimes_due_idx", table_name="showtimes")
    op.drop_table("showtimes")
