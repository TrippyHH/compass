"""Add the nullable execution summary to model call metadata."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("model_call", sa.Column("execution", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("model_call", "execution")
