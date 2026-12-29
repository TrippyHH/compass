"""看板资产、预计算与经验审计。跨库 ID 仅做逻辑引用。"""

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB

from compass_agent.database import Base

DOCUMENT = JSON().with_variant(JSONB, "postgresql")


def col(name, kind, optional=False, default=None):
    return Column(name, kind, nullable=optional, server_default=default)


def stamp(name, optional=False):
    return col(name, DateTime(timezone=True), optional)


def entity(name, *fields):
    return Table(
        name,
        Base.metadata,
        Column("id", Uuid, primary_key=True),
        col("tenant_id", Uuid),
        col("workspace_id", Uuid),
        *fields,
        stamp("created_at"),
    )


def source():
    return (
        col("source_run_id", Uuid),
        col("source_session_id", Uuid),
        col("created_by_user_id", Uuid),
        col("learned_version_id", Uuid, True),
        stamp("updated_at"),
        stamp("published_at", True),
    )


def dashboard_ref():
    return Column(
        "dashboard_id", Uuid, ForeignKey("dashboard_asset.id", ondelete="CASCADE"), nullable=False
    )


assets = entity(
    "dashboard_asset",
    col("title", String(160)),
    col("category", String(32)),
    col("status", String(16)),
    col("spec_json", DOCUMENT),
    col("bindings_json", DOCUMENT),
    col("summary_json", DOCUMENT),
    col("spec_revision", Integer, default="1"),
    col("query_revision", Integer, default="1"),
    col("refresh_health", String(24), default="healthy"),
    col("validation_warnings_json", DOCUMENT, True),
    col("skill_name", String(64)),
    col("skill_version", String(32)),
    col("validation_receipt", String(64)),
    col("plan_ciphertext", LargeBinary, True),
    col("daily", Boolean, default="false"),
    stamp("refreshed_at", True),
    stamp("expires_at", True),
    *source(),
)
Index(
    "idx_dashboard_asset_scope_cat",
    assets.c.tenant_id,
    assets.c.workspace_id,
    assets.c.category,
    assets.c.status,
    assets.c.published_at.desc(),
)

points = Table(
    "dashboard_dataset_point",
    Base.metadata,
    Column("id", BigInteger, primary_key=True),
    dashboard_ref(),
    col("dataset_id", String(64)),
    col("stat_date", Date),
    col("dims_json", DOCUMENT),
    col("dims_hash", String(32)),
    col("metrics_json", DOCUMENT),
    stamp("updated_at"),
    UniqueConstraint(
        "dashboard_id", "dataset_id", "stat_date", "dims_hash", name="uq_dashboard_point_key"
    ),
)
Index(
    "idx_dashboard_point_range",
    points.c.dashboard_id,
    points.c.dataset_id,
    points.c.stat_date.desc(),
)
Index(
    "idx_dashboard_point_dims_gin",
    points.c.dims_json,
    postgresql_using="gin",
    postgresql_ops={"dims_json": "jsonb_path_ops"},
)
snapshots = Table(
    "dashboard_dataset_snapshot",
    Base.metadata,
    Column("id", Uuid, primary_key=True),
    dashboard_ref(),
    col("dataset_id", String(64)),
    col("as_of_date", Date),
    col("schema_json", DOCUMENT),
    col("rows_json", DOCUMENT),
    col("row_count", Integer),
    stamp("updated_at"),
    UniqueConstraint("dashboard_id", "dataset_id", "as_of_date", name="uq_dashboard_snapshot_key"),
)
reports = entity(
    "report_asset",
    dashboard_ref(),
    col("status", String(16)),
    col("title", String(160)),
    col("excerpt", String(300)),
    col("markdown_body", Text),
    *source(),
    UniqueConstraint("dashboard_id", name="uq_report_dashboard"),
)
Index(
    "idx_report_asset_scope",
    reports.c.tenant_id,
    reports.c.workspace_id,
    reports.c.status,
    reports.c.published_at.desc(),
)

scope = ("tenant_id", "workspace_id", "skill_name")
versions = entity(
    "skill_learned_version",
    col("skill_name", String(64)),
    col("file_key", String(64)),
    col("version_no", Integer),
    col("parent_version_id", Uuid, True),
    col("is_active", Boolean, default="false"),
    col("content", Text),
    col("content_sha256", String(64)),
    col("token_count", Integer),
    col("diff_unified", Text),
    col("signal_source", String(24)),
    col("source_run_id", Uuid, True),
    col("actor_user_id", Uuid),
    UniqueConstraint(*scope, "file_key", "version_no", name="uq_skill_learned_ver"),
)
jobs = entity(
    "skill_evolution_job",
    col("skill_name", String(64)),
    col("source_run_id", Uuid),
    col("source_trace_id", String(64), True),
    col("signal_source", String(24)),
    col("signal_hash", String(64)),
    col("payload_json", DOCUMENT),
    col("actor_user_id", Uuid),
    col("status", String(16)),
    col("attempts", Integer, default="0"),
    col("lease_owner", String(64), True),
    stamp("lease_until", True),
    col("last_error", Text, True),
    stamp("updated_at"),
    UniqueConstraint(*scope, "source_run_id", "signal_hash", name="uq_skill_evo_job_dedup"),
)
Index(
    "uq_skill_learned_active",
    *(versions.c[k] for k in (*scope, "file_key")),
    unique=True,
    postgresql_where=text("is_active = true"),
)
Index("ix_skill_job_pending", jobs.c.status, jobs.c.created_at)
TABLES = (assets, points, snapshots, reports, versions, jobs)
