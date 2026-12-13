"""Add fenced Worker attempts and versioned execution checkpoints."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "analysis_attempt",
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("worker_id", sa.String(120), nullable=False),
        sa.Column("boot_id", sa.String(120), nullable=False),
        sa.Column("epoch", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="running"),
        sa.Column("error_code", sa.String(80)),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["run_id"], ["analysis_run.run_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("attempt_id", name="pk_analysis_attempt"),
        sa.UniqueConstraint("run_id", "attempt_no", name="ux_analysis_attempt_run_no"),
        sa.CheckConstraint(
            "status IN ('running','completed','failed','lease_lost','canceled')",
            name="ck_analysis_attempt_status",
        ),
        sa.CheckConstraint("attempt_no > 0 AND epoch > 0", name="ck_analysis_attempt_counters"),
    )
    op.create_index("ix_analysis_attempt_run_started", "analysis_attempt", ["run_id", "started_at"])
    op.create_table(
        "analysis_checkpoint",
        sa.Column("checkpoint_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("event_seq", sa.Integer(), nullable=False),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["run_id"], ["analysis_run.run_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("checkpoint_id", name="pk_analysis_checkpoint"),
        sa.UniqueConstraint("run_id", "version", name="ux_analysis_checkpoint_run_version"),
        sa.CheckConstraint(
            "version > 0 AND schema_version > 0 AND event_seq >= 0",
            name="ck_analysis_checkpoint_counters",
        ),
    )
    op.create_index(
        "ix_analysis_checkpoint_run_version", "analysis_checkpoint", ["run_id", "version"]
    )


def downgrade() -> None:
    op.drop_index("ix_analysis_checkpoint_run_version", table_name="analysis_checkpoint")
    op.drop_table("analysis_checkpoint")
    op.drop_index("ix_analysis_attempt_run_started", table_name="analysis_attempt")
    op.drop_table("analysis_attempt")
