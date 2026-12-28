from datetime import datetime
from uuid import UUID

from sqlalchemy import JSON, CheckConstraint, DateTime, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from compass_agent.database import Base


class PluginCatalogItem(Base):
    __tablename__ = "plugin_catalog_item"
    __table_args__ = (
        Index(
            "uq_plugin_public_slug",
            "slug",
            unique=True,
            postgresql_where=text("visibility='platform_public'"),
            sqlite_where=text("visibility='platform_public'"),
        ),
        Index(
            "uq_plugin_private_slug",
            "owner_tenant_id",
            "slug",
            unique=True,
            postgresql_where=text("visibility='tenant_private'"),
            sqlite_where=text("visibility='tenant_private'"),
        ),
        CheckConstraint("slug ~ '^[a-z][a-z0-9_]{2,39}$'", name="ck_plugin_slug").ddl_if(
            dialect="postgresql"
        ),
        CheckConstraint("asset_type = 'mcp_remote'", name="ck_plugin_type"),
        CheckConstraint(
            "status in ('draft','pending_review','published','disabled')", name="ck_plugin_status"
        ),
        CheckConstraint(
            "visibility in ('tenant_private','platform_public') and "
            "(visibility='platform_public' or owner_tenant_id is not null)",
            name="ck_plugin_scope",
        ),
        CheckConstraint("revision > 0", name="ck_plugin_revision"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(40))
    asset_type: Mapped[str] = mapped_column(String(24), server_default="mcp_remote")
    source: Mapped[str] = mapped_column(String(24))
    visibility: Mapped[str] = mapped_column(String(24))
    owner_tenant_id: Mapped[UUID | None]
    name: Mapped[str] = mapped_column(String(80))
    summary: Mapped[str] = mapped_column(String(300))
    endpoint: Mapped[str] = mapped_column(String(2048))
    auth_type: Mapped[str] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(24))
    discovered_tools_json: Mapped[list] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    last_check_json: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    review_comment: Mapped[str | None] = mapped_column(Text)
    revision: Mapped[int]
    created_by_user_id: Mapped[UUID]
    reviewed_by_user_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
