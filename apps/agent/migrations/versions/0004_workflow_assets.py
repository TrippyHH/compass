"""Add owner-scoped workflow assets."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workflow_asset",
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("definition_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("runner_api_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("entry_contract", sa.String(length=64), nullable=False),
        sa.Column("script_source", sa.Text(), nullable=False),
        sa.Column("script_sha256", sa.LargeBinary(), nullable=False),
        sa.Column("metadata_revision", sa.Integer(), nullable=False, server_default="1"),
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
        sa.PrimaryKeyConstraint("asset_id", name="pk_workflow_asset"),
        sa.CheckConstraint("name = btrim(name) AND name <> ''", name="ck_workflow_asset_name"),
        sa.CheckConstraint("status IN ('active', 'disabled')", name="ck_workflow_asset_status"),
        sa.CheckConstraint(
            "definition_version = 1 AND runner_api_version = 1",
            name="ck_workflow_asset_versions",
        ),
        sa.CheckConstraint(
            "entry_contract = btrim(entry_contract) AND entry_contract <> ''",
            name="ck_workflow_asset_contract",
        ),
        sa.CheckConstraint(
            "octet_length(script_source) BETWEEN 1 AND 16384",
            name="ck_workflow_asset_source",
        ),
        sa.CheckConstraint("octet_length(script_sha256) = 32", name="ck_workflow_asset_sha256"),
        sa.CheckConstraint("metadata_revision >= 1", name="ck_workflow_asset_metadata_revision"),
        sa.UniqueConstraint(
            "tenant_id",
            "workspace_id",
            "owner_user_id",
            "runner_api_version",
            "entry_contract",
            "script_sha256",
            name="uq_workflow_asset_scope_script",
        ),
    )
    op.create_index(
        "ix_workflow_asset_scope_updated",
        "workflow_asset",
        ["tenant_id", "workspace_id", "owner_user_id", "updated_at", "asset_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_workflow_asset_scope_updated", table_name="workflow_asset")
    op.drop_table("workflow_asset")
