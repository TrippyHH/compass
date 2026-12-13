"""Persist sequenced Run events for reconnect and timeline reads."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "analysis_run_event",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(80), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["run_id"], ["analysis_run.run_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("event_id", name="pk_analysis_run_event"),
        sa.UniqueConstraint("run_id", "seq", name="ux_analysis_run_event_seq"),
        sa.CheckConstraint("seq > 0", name="ck_analysis_run_event_seq"),
    )
    op.create_index("ix_analysis_run_event_run_seq", "analysis_run_event", ["run_id", "seq"])


def downgrade() -> None:
    op.drop_index("ix_analysis_run_event_run_seq", table_name="analysis_run_event")
    op.drop_table("analysis_run_event")
