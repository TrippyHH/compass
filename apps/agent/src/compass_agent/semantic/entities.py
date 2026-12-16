"""Agent 语义运行时私有引用表 ORM 定义（Feature 974，agent/main 0017）。

说明：
- 本表仅存 Agent 侧会话私有引用（计划 query_ref、分页游标、正式/开放查询回执、选择与草稿），
  正文全部经 ``PrivateState`` AES-GCM 加密后写入 ``private_payload``，不暴露业务明细。
- Run 固定的语义发布清单 ID 与摘要直接记录在
  ``agent_run.config_snapshot.contextRuntime.registry``，
  不再额外建重复的 ``semantic_run_binding`` 表。
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, LargeBinary, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from compass_agent.database import Base

SEMANTIC_TABLES = {"semantic_metric_offer"}


class SemanticMetricOffer(Base):
    """会话/Run 级加密语义引用表（计划、游标、正式/开放回执、选择与草稿提议）。"""

    __tablename__ = "semantic_metric_offer"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('query_plan','search_cursor','formal_result',"
            "'open_result','choice','draft_offer')",
            name="ck_semantic_metric_offer_kind",
        ),
        CheckConstraint(
            "status IN ('active','consumed','saved','dismissed','expired','revoked')",
            name="ck_semantic_metric_offer_status",
        ),
        Index("ix_semantic_metric_offer_run_kind", "run_id", "kind", "status"),
        Index("ix_semantic_metric_offer_session_owner", "session_id", "owner_id", "kind", "status"),
        Index("ix_semantic_metric_offer_expires", "expires_at"),
    )

    offer_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    session_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("agent_session.id"),
        nullable=False,
    )
    run_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("agent_run.id"),
        nullable=False,
    )
    owner_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    private_payload: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
