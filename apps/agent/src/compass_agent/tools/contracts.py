"""Minimal M4 tool contracts: binding policy, invocation and typed errors."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from compass_agent.schemas import ArtifactView, ToolDefinition, TrustedContext

ToolEffect = Literal["read_only", "local_artifact", "external_write", "unknown"]
ToolApproval = Literal["none", "required"]


@dataclass(frozen=True, slots=True)
class ToolPolicy:
    effect: ToolEffect = "read_only"
    approval: ToolApproval = "none"


@dataclass(frozen=True, slots=True)
class ToolSpec:
    definition: ToolDefinition
    policy: ToolPolicy
    handler: Callable[[dict, ToolInvocation], Awaitable[ToolOutcome]]

    @property
    def name(self) -> str:
        return self.definition.function.name


@dataclass(slots=True)
class ToolInvocation:
    run_id: UUID
    step_id: UUID
    tool_call_id: str
    context: TrustedContext
    control: Any
    budget: Any
    artifacts: Any
    extra: dict[str, Any] = field(default_factory=dict)
    # 供已获批动作的适配器用作远端幂等键和回执查询键。
    action_id: UUID | None = None


@dataclass(slots=True)
class ToolOutcome:
    status: Literal["ok", "empty", "error"]
    data: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    artifacts: list[ArtifactView] = field(default_factory=list)


class ToolRejected(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or "工具调用被拒绝。"
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class ApprovalProposal:
    approval_id: UUID
    tool_name: str
    effect: ToolEffect
    arguments_preview: str
    reason: str = "该工具需要人工批准后才能执行。"
    policy: str = "approval_required"


class ApprovalRequired(Exception):
    def __init__(self, proposal: ApprovalProposal) -> None:
        self.proposal = proposal
        super().__init__("approval_required")


class ToolEffectUnconfirmed(Exception):
    """已进入写工具处理器，但尚无可验证的结果，必须核对原动作。"""

    def __init__(self, action_id: UUID) -> None:
        self.action_id = action_id
        super().__init__("tool_effect_unconfirmed")


__all__ = [
    "ApprovalProposal",
    "ApprovalRequired",
    "ToolApproval",
    "ToolEffect",
    "ToolInvocation",
    "ToolOutcome",
    "ToolPolicy",
    "ToolRejected",
    "ToolSpec",
]
