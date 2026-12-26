"""Store diet and allergen restrictions for the current order."""

import sqlalchemy as sa
from alembic import op

revision = "859f3d443a27"
down_revision = "c513b9075f7d"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("order_restrictions", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("users", "order_restrictions")
