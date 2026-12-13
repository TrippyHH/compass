"""Add durable dispatch and fenced worker leases for analysis runs."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "analysis_job",
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="ready"),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("worker_id", sa.String(120)),
        sa.Column("boot_id", sa.String(120)),
        sa.Column("lease_token", sa.String(80)),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("epoch", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["run_id"], ["analysis_run.run_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("job_id", name="pk_analysis_job"),
        sa.UniqueConstraint("run_id", name="ux_analysis_job_run"),
        sa.CheckConstraint(
            "status IN ('ready','leased','reclaiming','done','blocked','canceled')",
            name="ck_analysis_job_status",
        ),
        sa.CheckConstraint("epoch >= 0 AND attempts >= 0", name="ck_analysis_job_counters"),
    )
    op.create_index(
        "ix_analysis_job_ready", "analysis_job", ["status", "available_at", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_analysis_job_ready", table_name="analysis_job")
    op.drop_table("analysis_job")
