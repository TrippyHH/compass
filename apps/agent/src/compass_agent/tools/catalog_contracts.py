"""Static tool declarations shared by discovery and per-Run registration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from compass_agent.schemas import ToolDefinition
from compass_agent.tools.contracts import InProcessBinding, RegisteredTool, ToolPolicy
from compass_agent.tools.registry import bounded_payload, parse_arguments

if TYPE_CHECKING:
    from compass_agent.documents.service import DocumentTools
    from compass_agent.scheduler.service import ScheduleService


@dataclass(frozen=True)
class CatalogContext:
    """单次 Run 的工具目录启用上下文（统一驱动模型声明与执行注册）。"""

    enabled: frozenset[str]
    database: bool = False
    sandbox: bool = False
    workflow: bool = False
    # 语义治理四类细粒度能力开关（与 ToolSpec.capability 保持一一对应）
    semantic_read: bool = False
    semantic_query: bool = False
    semantic_propose: bool = False
    semantic_govern: bool = False
    schedules: ScheduleService | None = None
    schedule_effect: Callable | None = None
    documents: DocumentTools | None = None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    category: Literal["builtin", "business"]
    capability: str
    definition: Callable[[CatalogContext], ToolDefinition | None]
    available: Callable[[CatalogContext], bool]
    parallel_safe: bool = False
    orchestrates: bool = False
    factory: Callable[[], RegisteredTool] | None = None
    context_factory: Callable[[CatalogContext], RegisteredTool] | None = None

    def register(self, context: CatalogContext, handler: Callable) -> RegisteredTool:
        if self.context_factory is not None:
            return self.context_factory(context)
        if self.factory is not None:
            return self.factory()
        return RegisteredTool(
            self.name,
            self.definition(context),
            ToolPolicy(),
            InProcessBinding(handler(self.name), orchestrates=self.orchestrates),
            parse_arguments,
            lambda args, execution: execution.require_running(),
            bounded_payload,
            parallel_safe=self.parallel_safe,
        )
