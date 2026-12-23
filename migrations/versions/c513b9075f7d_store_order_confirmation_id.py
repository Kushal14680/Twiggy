"""Store the final confirmation ID for idempotent order placement."""

import sqlalchemy as sa
from alembic import op

revision = "c513b9075f7d"
down_revision = "b21edb7ba6b3"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("orders", sa.Column("confirmation_id", sa.String(length=36), nullable=True))
    op.create_unique_constraint("uq_orders_confirmation_id", "orders", ["confirmation_id"])


def downgrade():
    op.drop_constraint("uq_orders_confirmation_id", "orders", type_="unique")
    op.drop_column("orders", "confirmation_id")
