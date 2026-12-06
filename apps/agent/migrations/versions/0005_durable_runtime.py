"""Add durable analysis sessions, messages, runs and waits."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "analysis_session",
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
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
        sa.PrimaryKeyConstraint("session_id", name="pk_analysis_session"),
        sa.CheckConstraint("status IN ('active', 'archived')", name="ck_analysis_session_status"),
    )
    op.create_index(
        "ix_analysis_session_scope_updated",
        "analysis_session",
        ["tenant_id", "workspace_id", "owner_user_id", "updated_at"],
    )

    op.create_table(
        "analysis_message",
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("meta", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["analysis_session.session_id"],
            name="fk_analysis_message_session",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("message_id", name="pk_analysis_message"),
        sa.UniqueConstraint("session_id", "sequence", name="ux_analysis_message_sequence"),
    )
    op.create_index(
        "ix_analysis_message_session",
        "analysis_message",
        ["session_id", "sequence"],
    )

    op.create_table(
        "analysis_run",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="running"),
        sa.Column("result", sa.JSON()),
        sa.Column("events", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json")),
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
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["analysis_session.session_id"],
            name="fk_analysis_run_session",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("run_id", name="pk_analysis_run"),
        sa.UniqueConstraint("request_id", name="ux_analysis_run_request"),
        sa.CheckConstraint(
            "status IN ('running','waiting','paused','cancelling','completed','failed','canceled')",
            name="ck_analysis_run_status",
        ),
    )
    op.create_index("ix_analysis_run_session", "analysis_run", ["session_id", "created_at"])
    op.create_index("ix_analysis_run_status", "analysis_run", ["status", "updated_at"])

    op.create_table(
        "analysis_wait",
        sa.Column("wait_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("proposal", sa.JSON()),
        sa.Column("approval", sa.JSON()),
        sa.Column("message", sa.String(length=400), nullable=False, server_default=""),
        sa.Column("decision", sa.String(length=16)),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["analysis_run.run_id"],
            name="fk_analysis_wait_run",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("wait_id", name="pk_analysis_wait"),
        sa.UniqueConstraint("run_id", name="ux_analysis_wait_run"),
        sa.CheckConstraint(
            "status IN ('pending','approved','rejected','expired')",
            name="ck_analysis_wait_status",
        ),
    )
    op.create_index("ix_analysis_wait_status_expiry", "analysis_wait", ["status", "expires_at"])


def downgrade() -> None:
    op.drop_index("ix_analysis_wait_status_expiry", table_name="analysis_wait")
    op.drop_table("analysis_wait")
    op.drop_index("ix_analysis_run_status", table_name="analysis_run")
    op.drop_index("ix_analysis_run_session", table_name="analysis_run")
    op.drop_table("analysis_run")
    op.drop_index("ix_analysis_message_session", table_name="analysis_message")
    op.drop_table("analysis_message")
    op.drop_index("ix_analysis_session_scope_updated", table_name="analysis_session")
    op.drop_table("analysis_session")
