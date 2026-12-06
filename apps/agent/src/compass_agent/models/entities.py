"""ORM entities for model configuration, change history and call metadata."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from compass_agent.database import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class ModelProvider(Base):
    __tablename__ = "model_provider"
    __table_args__ = (
        CheckConstraint("kind IN ('llm', 'decision')", name="ck_model_provider_kind"),
        CheckConstraint(
            "adapter IN ('litellm_chat', 'systemone_decision')",
            name="ck_model_provider_adapter",
        ),
        CheckConstraint(
            "kind <> 'decision' OR chat_visible = false",
            name="ck_model_provider_decision_hidden",
        ),
        CheckConstraint(
            "version > 0 AND binding_version > 0 AND binding_version <= version",
            name="ck_model_provider_versions",
        ),
        Index("ux_model_provider_alias", text("lower(trim(alias))"), unique=True),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    catalog_id: Mapped[str] = mapped_column(String(200), nullable=False)
    vendor: Mapped[str] = mapped_column(String(200), nullable=False)
    api_model: Mapped[str] = mapped_column(String(200), nullable=False)
    sdk_model: Mapped[str | None] = mapped_column(String(200))
    alias: Mapped[str] = mapped_column(String(80), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    adapter: Mapped[str] = mapped_column(String(30), nullable=False)
    base_url: Mapped[str] = mapped_column(String(2048), nullable=False, default="")
    api_key_ciphertext: Mapped[str] = mapped_column(Text, nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    chat_visible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    binding_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    updated_by: Mapped[UUID | None] = mapped_column(Uuid)


class ModelChange(Base):
    __tablename__ = "model_change"
    __table_args__ = (Index("ix_model_change_provider_time", "provider_id", "created_at"),)

    operation_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    provider_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("model_provider.id", ondelete="RESTRICT"), nullable=False
    )
    actor_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    request_mac: Mapped[str] = mapped_column(String(64), nullable=False)
    before_version: Mapped[int | None] = mapped_column(Integer)
    after_version: Mapped[int] = mapped_column(Integer, nullable=False)
    changed_fields: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class ModelCall(Base):
    __tablename__ = "model_call"
    __table_args__ = (
        CheckConstraint("purpose IN ('test', 'chat')", name="ck_model_call_purpose"),
        CheckConstraint(
            "status IN ('running', 'completed', 'failed', 'canceled', 'incomplete')",
            name="ck_model_call_status",
        ),
        CheckConstraint(
            "(purpose = 'test' AND tenant_id IS NULL AND workspace_id IS NULL)"
            " OR (purpose = 'chat' AND tenant_id IS NOT NULL AND workspace_id IS NOT NULL)",
            name="ck_model_call_scope",
        ),
        Index("ix_model_call_provider_time", "provider_id", "purpose", "started_at"),
        Index("ix_model_call_actor_time", "tenant_id", "actor_user_id", "started_at"),
    )

    call_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    provider_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("model_provider.id", ondelete="RESTRICT"), nullable=False
    )
    config_version: Mapped[int] = mapped_column(Integer, nullable=False)
    binding_version: Mapped[int] = mapped_column(Integer, nullable=False)
    requested_model: Mapped[str] = mapped_column(String(200), nullable=False)
    response_model: Mapped[str | None] = mapped_column(String(200))
    purpose: Mapped[str] = mapped_column(String(20), nullable=False)
    actor_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    tenant_id: Mapped[UUID | None] = mapped_column(Uuid)
    workspace_id: Mapped[UUID | None] = mapped_column(Uuid)
    capability_summary: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    usage: Mapped[dict | None] = mapped_column(JSON)
    error_code: Mapped[str | None] = mapped_column(String(80))
    upstream_request_id: Mapped[str | None] = mapped_column(String(200))
    upstream_outcome_unknown: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # Bounded attempt summary; null for rows written before lesson 13 and for
    # calls that never reached the executor.
    execution: Mapped[dict | None] = mapped_column(JSON)


class WorkflowAsset(Base):
    """Owner-scoped immutable workflow source with versioned metadata."""

    __tablename__ = "workflow_asset"
    __table_args__ = (
        CheckConstraint("length(name) > 0", name="ck_workflow_asset_name"),
        CheckConstraint("status IN ('active', 'disabled')", name="ck_workflow_asset_status"),
        CheckConstraint(
            "definition_version = 1 AND runner_api_version = 1",
            name="ck_workflow_asset_versions",
        ),
        CheckConstraint("length(entry_contract) > 0", name="ck_workflow_asset_contract"),
        CheckConstraint("metadata_revision >= 1", name="ck_workflow_asset_metadata_revision"),
        UniqueConstraint(
            "tenant_id",
            "workspace_id",
            "owner_user_id",
            "runner_api_version",
            "entry_contract",
            "script_sha256",
            name="uq_workflow_asset_scope_script",
        ),
        Index(
            "ix_workflow_asset_scope_updated",
            "tenant_id",
            "workspace_id",
            "owner_user_id",
            "updated_at",
            "asset_id",
        ),
    )

    asset_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    owner_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    definition_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    runner_api_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    entry_contract: Mapped[str] = mapped_column(String(64), nullable=False)
    script_source: Mapped[str] = mapped_column(Text, nullable=False)
    script_sha256: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    metadata_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class AnalysisSession(Base):
    __tablename__ = "analysis_session"
    __table_args__ = (
        Index(
            "ix_analysis_session_scope_updated",
            "tenant_id",
            "workspace_id",
            "owner_user_id",
            "updated_at",
        ),
        CheckConstraint("status IN ('active', 'archived')", name="ck_analysis_session_status"),
    )

    session_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    owner_user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class AnalysisMessage(Base):
    __tablename__ = "analysis_message"
    __table_args__ = (
        UniqueConstraint("session_id", "sequence", name="ux_analysis_message_sequence"),
        Index("ix_analysis_message_session", "session_id", "sequence"),
    )

    message_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    session_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("analysis_session.session_id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    meta: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class AnalysisRun(Base):
    __tablename__ = "analysis_run"
    __table_args__ = (
        UniqueConstraint("request_id", name="ux_analysis_run_request"),
        Index("ix_analysis_run_session", "session_id", "created_at"),
        Index("ix_analysis_run_status", "status", "updated_at"),
        CheckConstraint(
            "status IN ('running','waiting','paused','cancelling','completed','failed','canceled')",
            name="ck_analysis_run_status",
        ),
    )

    run_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    session_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("analysis_session.session_id", ondelete="CASCADE"), nullable=False
    )
    request_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    result: Mapped[dict | None] = mapped_column(JSON)
    events: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class AnalysisWait(Base):
    __tablename__ = "analysis_wait"
    __table_args__ = (
        UniqueConstraint("run_id", name="ux_analysis_wait_run"),
        Index("ix_analysis_wait_status_expiry", "status", "expires_at"),
        CheckConstraint(
            "status IN ('pending','approved','rejected','expired')",
            name="ck_analysis_wait_status",
        ),
    )

    wait_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    run_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("analysis_run.run_id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    proposal: Mapped[dict | None] = mapped_column(JSON)
    approval: Mapped[dict | None] = mapped_column(JSON)
    message: Mapped[str] = mapped_column(String(400), nullable=False, default="")
    decision: Mapped[str | None] = mapped_column(String(16))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
