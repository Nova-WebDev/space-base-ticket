import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("payments_pkey", "payments", type_="primary")
    op.create_primary_key("payments_pkey", "payments", ["payment_ref"])
    op.create_index("payments_reservation_idx", "payments", ["reservation_id"])


def downgrade() -> None:
    op.drop_index("payments_reservation_idx", table_name="payments")
    op.drop_constraint("payments_pkey", "payments", type_="primary")
    op.create_primary_key("payments_pkey", "payments", ["reservation_id"])
