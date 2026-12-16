"""Context Runtime 核心契约与不可变数据结构（对应 TECH_DESIGN.md 图 2）。

所有跨阶段装配材料（来源、访问凭据、上下文条目、选择决策、压缩记录与已准备请求帧）
均以不可变 dataclass 表达，确保 Journal 密封、跨副本重放与 OTel 脱敏观测口径一致。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any, Literal, cast
from uuid import UUID

from compass_agent.harness.context import ContextLimit
from compass_agent.schemas import ChatMessage, GenerateInput

TaskType = Literal["business_qa", "data_analysis", "dashboard", "business_report"]
DeliverableType = Literal[
    "business_qa", "data_analysis", "dashboard", "business_report", "existing", "clarify"
]
ContextPhase = Literal["identify", "plan", "query", "analyze", "generate"]
TrustLevel = Literal["system_published", "trusted_metadata", "authorized_data", "user_input"]
SelectionDecision = Literal["selected", "dropped", "excluded"]
AccessKind = Literal[
    "workspace",
    "retail_tenant",
    "retail_region",
    "mcp",
    "ephemeral",
    "semantic_definition",
    "semantic_binding",
    "document",
]

# 单次模型输入帧的硬性 UTF-8 字节上界（与 harness/context.py 对齐）
FRAME_BYTE_LIMIT = 192 * 1024


def utf8_bytes(value: Any) -> int:
    """计算任意可序列化对象编码为紧凑 UTF-8 JSON 后的确切字节数。"""
    if isinstance(value, str):
        return len(value.encode("utf-8"))
    return len(
        json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    )


def estimate_tokens(byte_count: int) -> int:
    """保守估算 UTF-8 字节对应的输入 token 上界（中文约 1.5~2 字节/token，英文约 4 字节/token）。"""
    if byte_count <= 0:
        return 0
    return max(1, (byte_count + 1) // 2)


@dataclass(frozen=True, slots=True)
class SourceRef:
    """材料来源标识：绑定资产、数据连接、指标词条、MCP 或历史消息。"""

    kind: str  # "prompt" | "database" | "metric" | "mcp" | "conversation" | "artifact"
    key: str
    revision: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "key": self.key, "revision": self.revision}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SourceRef:
        return cls(
            kind=str(data.get("kind", "")),
            key=str(data.get("key", "")),
            revision=str(data.get("revision", "")),
        )


@dataclass(frozen=True, slots=True)
class AccessRef:
    """读取时必须重新核验的来源权限凭据（租户/工作空间/连接/区域/列）。"""

    tenant_id: str
    workspace_id: str
    binding: str
    revision: str = "1"
    kind: AccessKind = "workspace"
    role: str | None = None
    retail_tenant_id: int | None = None
    region_ids: tuple[int, ...] = ()
    columns: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "tenantId": self.tenant_id,
            "workspaceId": self.workspace_id,
            "binding": self.binding,
            "revision": self.revision,
            "kind": self.kind,
        }
        if self.role is not None:
            payload["role"] = self.role
        if self.retail_tenant_id is not None:
            payload["retailTenantId"] = self.retail_tenant_id
        if self.region_ids:
            payload["regionIds"] = list(self.region_ids)
        if self.columns:
            payload["columns"] = list(self.columns)
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AccessRef:
        raw_kind = str(data.get("kind", "workspace"))
        valid_kind: AccessKind = (
            cast(AccessKind, raw_kind)
            if raw_kind
            in {
                "workspace",
                "retail_tenant",
                "retail_region",
                "mcp",
                "ephemeral",
                "semantic_definition",
                "semantic_binding",
                "document",
            }
            else "ephemeral"
        )
        return cls(
            tenant_id=str(data.get("tenantId") or data.get("tenant_id") or ""),
            workspace_id=str(data.get("workspaceId") or data.get("workspace_id") or ""),
            binding=str(data.get("binding") or ""),
            revision=str(data.get("revision") or "1"),
            kind=valid_kind,
            role=str(data["role"]) if data.get("role") else None,
            retail_tenant_id=(
                int(data["retailTenantId"]) if data.get("retailTenantId") is not None else None
            ),
            region_ids=tuple(int(r) for r in data.get("regionIds", ()) if r is not None),
            columns=tuple(str(c) for c in data.get("columns", ()) if isinstance(c, str)),
        )


@dataclass(frozen=True, slots=True)
class DeliveryIntent:
    """内部二元路由结果：既保留 40 场景 ID，也明确最终交付形态。"""

    scene_id: str
    deliverable: DeliverableType


@dataclass(frozen=True, slots=True)
class ContextRequest:
    """单次逻辑模型步骤的上下文装配请求参数。"""

    run_id: UUID
    step_key: str
    tenant_id: UUID
    workspace_id: UUID
    scope_profile: str
    task: TaskType
    scene: str
    phase: ContextPhase
    generation: int
    binding_version: int
    policy_version: str = "l21-v2"
    policy_digest: str = ""
    deliverable: DeliverableType = "business_qa"
    period: str | None = None
    unit: str | None = None
    audience: str | None = None


@dataclass(frozen=True, slots=True)
class ContextItem:
    """进入 Collect -> Select -> Compact -> Assemble 流水线的带来源消息单元。"""

    item_id: str
    kind: str  # "system" | "metric" | "history" | "question" | "observation" | "output_protocol"
    message: ChatMessage
    source: SourceRef
    group: str
    required: bool
    access: AccessRef | None = None
    trust: TrustLevel = "authorized_data"
    data_as_of: str | None = None
    byte_bound: int = 0


@dataclass(frozen=True, slots=True)
class Selection:
    """单项材料的保留、压缩丢弃或前置排除审计记录（不包含敏感正文）。"""

    item: str
    decision: SelectionDecision
    reason: str
    kind: str
    trust: TrustLevel
    source: SourceRef
    group: str
    role: str
    byte_bound: int
    access: AccessRef | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "item": self.item,
            "decision": self.decision,
            "reason": self.reason,
            "kind": self.kind,
            "trust": self.trust,
            "source": self.source.to_dict(),
            "group": self.group,
            "role": self.role,
            "byteBound": self.byte_bound,
            "access": self.access.to_dict() if self.access is not None else None,
        }


@dataclass(frozen=True, slots=True)
class Compaction:
    """预算裁剪阶段移除整组旧材料前后的字节变化记录。"""

    group: str
    before: int
    after: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class PreparedContext:
    """上下文装配最终产物：待派发的 GenerateInput 与可持久化、可观测的完整收据。"""

    request: GenerateInput
    receipt: dict[str, Any] = field(default_factory=dict)
    selections: tuple[Selection, ...] = ()
    compactions: tuple[Compaction, ...] = ()


__all__ = [
    "FRAME_BYTE_LIMIT",
    "AccessKind",
    "AccessRef",
    "Compaction",
    "ContextItem",
    "ContextLimit",
    "ContextPhase",
    "ContextRequest",
    "DeliverableType",
    "DeliveryIntent",
    "PreparedContext",
    "Selection",
    "SelectionDecision",
    "SourceRef",
    "TaskType",
    "TrustLevel",
    "estimate_tokens",
    "utf8_bytes",
]
