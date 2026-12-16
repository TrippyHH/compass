"""加密语义私有引用仓储（封装 semantic_metric_offer 表读写、过期与检索预算门控）。

关键不变量：
- 所有私有正文（计划参数、搜索游标、正式/开放查询回执、用户选择、草稿提议）全部经
  ``PrivateState.seal(run_id, "semantic_offer", payload)`` AES-GCM 加密落库；
- 每次读取强制核对 ``owner_id``、``expires_at``、``status`` 以及作用域（Run 级或 Session 级），
  防止跨用户、跨 Run 重放计划或越权读取过期结果；
- 单次 Run 最多接受 8 轮不同检索（``MAX_SEARCH_ROUNDS_PER_RUN = 8``），同一 ``call_id``
  重放直接返回上次页结果而不重复消耗预算。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from compass_agent.models.errors import ModelError
from compass_agent.runtime.private_state import PrivateState
from compass_agent.semantic.entities import SemanticMetricOffer

OfferKind = Literal[
    "query_plan",
    "search_cursor",
    "formal_result",
    "open_result",
    "choice",
    "draft_offer",
]
OfferStatus = Literal["active", "consumed", "saved", "dismissed", "expired", "revoked"]

# 单个 Run 允许的最大不重复语义检索轮数（TECH_DESIGN §3.3）
MAX_SEARCH_ROUNDS_PER_RUN = 8


def _now() -> datetime:
    return datetime.now(UTC)


class SemanticOfferStore:
    """面向 semantic_metric_offer 表的加密持久化服务。"""

    def __init__(self, engine: Engine, private_state: PrivateState | str) -> None:
        self._engine = engine
        self._private = (
            private_state
            if isinstance(private_state, PrivateState)
            else PrivateState(private_state)
        )

    def create(
        self,
        *,
        session_id: UUID,
        run_id: UUID,
        owner_id: UUID,
        kind: OfferKind,
        payload: dict[str, Any],
        ttl_hours: int = 24,
        offer_id: UUID | None = None,
    ) -> UUID:
        """加密写入一条新的语义私有引用并返回其唯一标识。"""
        oid = offer_id or uuid4()
        now = _now()
        sealed = self._private.seal(run_id, f"semantic_offer:{oid}", payload)
        row = SemanticMetricOffer(
            offer_id=oid,
            session_id=session_id,
            run_id=run_id,
            owner_id=owner_id,
            kind=kind,
            status="active",
            private_payload=sealed,
            expires_at=now + timedelta(hours=ttl_hours),
            created_at=now,
            updated_at=now,
        )
        with Session(self._engine) as tx:
            tx.add(row)
            tx.commit()
        return oid

    def load(
        self,
        offer_id: UUID,
        *,
        owner_id: UUID,
        kind: OfferKind | None = None,
        run_id: UUID | None = None,
        session_id: UUID | None = None,
        allow_statuses: tuple[OfferStatus, ...] = ("active",),
    ) -> tuple[SemanticMetricOffer, dict[str, Any]]:
        """校验归属、作用域、状态与有效期后解密并返回私有载荷。"""
        with Session(self._engine) as tx:
            row = tx.get(SemanticMetricOffer, offer_id)
            if row is None or row.owner_id != owner_id:
                raise ModelError("semantic_offer_not_found", 404)
            if kind is not None and row.kind != kind:
                raise ModelError("semantic_offer_not_found", 404)
            if run_id is not None and row.run_id != run_id:
                raise ModelError("semantic_access_denied", 403)
            if session_id is not None and row.session_id != session_id:
                raise ModelError("semantic_access_denied", 403)
            if row.status == "revoked":
                raise ModelError("semantic_access_denied", 403)
            now = _now()
            expires = row.expires_at
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=UTC)
            if expires <= now:
                if row.status == "active":
                    row.status = "expired"
                    row.updated_at = now
                    tx.commit()
                raise ModelError("semantic_offer_expired", 403)
            if row.status not in allow_statuses:
                raise ModelError("semantic_offer_not_found", 404)
            payload = self._private.open(
                row.run_id, f"semantic_offer:{row.offer_id}", row.private_payload
            )
            tx.expunge(row)
            return row, payload

    def list_offers(
        self,
        *,
        owner_id: UUID,
        session_id: UUID | None = None,
        run_id: UUID | None = None,
        kinds: tuple[OfferKind, ...] | None = None,
        statuses: tuple[OfferStatus, ...] = ("active",),
        limit: int = 50,
    ) -> list[tuple[SemanticMetricOffer, dict[str, Any]]]:
        """按所有者与会话/Run 列出未过期的加密私有引用（按时间倒序）。"""
        now = _now()
        with Session(self._engine) as tx:
            stmt = select(SemanticMetricOffer).where(
                SemanticMetricOffer.owner_id == owner_id,
                SemanticMetricOffer.status.in_(statuses),
                SemanticMetricOffer.expires_at > now,
            )
            if session_id is not None:
                stmt = stmt.where(SemanticMetricOffer.session_id == session_id)
            if run_id is not None:
                stmt = stmt.where(SemanticMetricOffer.run_id == run_id)
            if kinds is not None:
                stmt = stmt.where(SemanticMetricOffer.kind.in_(kinds))
            rows = tx.scalars(
                stmt.order_by(SemanticMetricOffer.created_at.desc()).limit(limit)
            ).all()
            out: list[tuple[SemanticMetricOffer, dict[str, Any]]] = []
            for row in rows:
                payload = self._private.open(
                    row.run_id, f"semantic_offer:{row.offer_id}", row.private_payload
                )
                tx.expunge(row)
                out.append((row, payload))
            return out

    def update_status(
        self,
        offer_id: UUID,
        *,
        owner_id: UUID,
        status: OfferStatus,
        payload_patch: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """原子更新引用状态并可选合并私有载荷。"""
        with Session(self._engine) as tx:
            row = tx.get(SemanticMetricOffer, offer_id)
            if row is None or row.owner_id != owner_id:
                raise ModelError("semantic_offer_not_found", 404)
            payload = self._private.open(
                row.run_id, f"semantic_offer:{row.offer_id}", row.private_payload
            )
            if payload_patch:
                payload = {**payload, **payload_patch}
                row.private_payload = self._private.seal(
                    row.run_id, f"semantic_offer:{row.offer_id}", payload
                )
            row.status = status
            row.updated_at = _now()
            tx.commit()
            return payload

    def check_and_record_search(
        self,
        *,
        session_id: UUID,
        run_id: UUID,
        owner_id: UUID,
        call_id: str,
        signature: str,
        result_page: dict[str, Any] | None = None,
    ) -> tuple[str, dict[str, Any] | None]:
        """校验单 Run 搜索预算与重复调用：

        返回 (状态, 已缓存页或 None)：
        - ``"replay"``：同一 ``call_id`` 重放，返回首次保存的页；
        - ``"budget_exhausted"``：重复同一搜索签名无新线索或超过 8 轮预算上限；
        - ``"ok"``：允许执行新检索（若同时传入 ``result_page`` 则立即落盘保存）。
        """
        existing = self.list_offers(
            owner_id=owner_id,
            run_id=run_id,
            kinds=("search_cursor",),
            statuses=("active",),
            limit=32,
        )
        # 仅统计带 signature 的检索轮次，跳过分页游标记录，避免带下一页的查询双倍消耗 8 轮预算
        rounds = [data for _row, data in existing if data.get("signature")]
        for data in rounds:
            if data.get("callId") == call_id:
                return "replay", data.get("page")
        for data in rounds:
            if data.get("signature") == signature:
                return "budget_exhausted", None
        if len(rounds) >= MAX_SEARCH_ROUNDS_PER_RUN:
            return "budget_exhausted", None
        if result_page is not None:
            self.create(
                session_id=session_id,
                run_id=run_id,
                owner_id=owner_id,
                kind="search_cursor",
                payload={"callId": call_id, "signature": signature, "page": result_page},
            )
        return "ok", None
