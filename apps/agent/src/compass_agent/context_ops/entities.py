"""业务正文只允许出现在认证加密的快照中。"""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from compass_agent.database import Base
from compass_agent.runtime.entities import DOCUMENT


class DecisionSummary(Base):
    __tablename__ = "context_decision_summary"
    __table_args__ = (
        Index(
            "idx_ctx_summary_tenant_skill",
            "tenant_id",
            "workspace_id",
            "created_at",
            "skill_trigger_mode",
        ),
        CheckConstraint(
            "skill_trigger_mode IN ('none','slash_manual','scene_hinted','model_auto')",
            name="ck_context_skill_mode",
        ),
        Index("idx_ctx_summary_tenant_created", "tenant_id", "workspace_id", "created_at"),
        Index("idx_ctx_summary_run_step", "tenant_id", "run_id", "created_at"),
        Index(
            "idx_ctx_summary_policy_scene", "tenant_id", "scene_id", "policy_digest", "created_at"
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    run_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    step_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    call_id: Mapped[UUID | None] = mapped_column(Uuid)
    trace_id: Mapped[str | None] = mapped_column(String(64))
    snapshot_ref: Mapped[str | None] = mapped_column(String(64))
    scene_id: Mapped[str] = mapped_column(String(64), nullable=False)
    task: Mapped[str] = mapped_column(String(32), nullable=False)
    phase: Mapped[str] = mapped_column(String(32), nullable=False)
    policy_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    semantic_version: Mapped[str | None] = mapped_column(String(64))
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    tokens_candidate: Mapped[int] = mapped_column(Integer, nullable=False)
    tokens_selected: Mapped[int] = mapped_column(Integer, nullable=False)
    tokens_after_compaction: Mapped[int] = mapped_column(Integer, nullable=False)
    token_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    cache_hit_tokens: Mapped[int | None] = mapped_column(Integer)
    candidate_count: Mapped[int] = mapped_column(Integer, nullable=False)
    selected_count: Mapped[int] = mapped_column(Integer, nullable=False)
    omitted_count: Mapped[int] = mapped_column(Integer, nullable=False)
    security_blocked_count: Mapped[int] = mapped_column(Integer, nullable=False)
    redacted_count: Mapped[int] = mapped_column(Integer, nullable=False)
    compaction_applied: Mapped[bool] = mapped_column(Boolean, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    skill_trigger_mode: Mapped[str] = mapped_column(String(24), default="none")
    active_skill_ids: Mapped[list] = mapped_column(DOCUMENT, default=list)
    skill_tokens: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64))
    source_breakdown_json: Mapped[dict] = mapped_column(DOCUMENT, nullable=False)
    funnel_json: Mapped[dict] = mapped_column(DOCUMENT, nullable=False)
    decisions_json: Mapped[list | dict] = mapped_column(DOCUMENT, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Snapshot(Base):
    __tablename__ = "context_snapshot"
    __table_args__ = (
        Index("idx_ctx_snapshot_tenant_run", "tenant_id", "workspace_id", "run_id"),
        Index("idx_ctx_snapshot_expires", "expires_at"),
    )
    snapshot_ref: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    run_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    step_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    min_trust_level: Mapped[str] = mapped_column(String(16), nullable=False)
    access_scope_json: Mapped[list] = mapped_column(DOCUMENT, nullable=False)
    data_classification: Mapped[str] = mapped_column(String(32), nullable=False)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SecurityEvent(Base):
    __tablename__ = "context_security_event"
    __table_args__ = (
        Index("idx_ctx_sec_tenant_time", "tenant_id", "workspace_id", "created_at"),
        Index("idx_ctx_sec_event_type", "tenant_id", "event_type", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    actor_id: Mapped[UUID | None] = mapped_column(Uuid)
    run_id: Mapped[UUID | None] = mapped_column(Uuid)
    step_id: Mapped[UUID | None] = mapped_column(Uuid)
    trace_id: Mapped[str | None] = mapped_column(String(64))
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    rule_code: Mapped[str] = mapped_column(String(64), nullable=False)
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False)
    source_kind: Mapped[str | None] = mapped_column(String(32))
    trust_level: Mapped[str | None] = mapped_column(String(16))
    target_ref: Mapped[str | None] = mapped_column(String(128))
    metadata_json: Mapped[dict] = mapped_column(DOCUMENT, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Badcase(Base):
    __tablename__ = "context_badcase"
    __table_args__ = (
        Index("idx_ctx_badcase_tenant_created", "tenant_id", "workspace_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    workspace_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    created_by: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    run_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    step_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    snapshot_ref: Mapped[str] = mapped_column(
        String(64), ForeignKey("context_snapshot.snapshot_ref"), nullable=False
    )
    scene_id: Mapped[str] = mapped_column(String(64), nullable=False)
    root_cause_category: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    policy_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    semantic_version: Mapped[str | None] = mapped_column(String(64))
    baseline_metrics_json: Mapped[dict] = mapped_column(DOCUMENT, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


TABLES = (DecisionSummary, Snapshot, SecurityEvent, Badcase)
