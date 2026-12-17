"""State and injected ports consumed by the inference harness."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol
from uuid import UUID

from compass_agent.execution_context import uuid4
from compass_agent.harness.controlled_run import ControlledRun
from compass_agent.schemas import (
    ChatMessage,
    RunCompleted,
    RunError,
    RunWaiting,
    ToolCall,
    ToolDefinition,
    WorkflowDraftView,
    WorkflowPeriods,
)
from compass_agent.tools.builtin.database import DatabaseResult
from compass_agent.tools.builtin.export import ExportCandidate
from compass_agent.tools.builtin.retail.handler import RetailQueryResult

if TYPE_CHECKING:
    from compass_agent.harness.tool_runtime import HarnessTools

StepStatus = Literal["running", "completed", "failed", "canceled"]


class WorkflowSession(Protocol):
    run: ControlledRun
    diagnosis_periods: WorkflowPeriods | None
    requires_parallel_review: bool
    save_offer: WorkflowDraftView | None

    @property
    def registered(self) -> Mapping[str, Any]: ...
    def tool_definitions(self) -> tuple[ToolDefinition, ...]: ...
    def owns_tool(self, name: str) -> bool: ...
    async def tool(self, call: ToolCall) -> tuple[dict, RunCompleted | RunWaiting | None]: ...
    async def load_catalog(self) -> str: ...
    async def dynamic(self, request: Any) -> dict: ...
    async def budget_proposal(
        self, periods: WorkflowPeriods, refs: list[str] | None
    ) -> RunWaiting: ...
    def event(
        self, source: str, key: str, status: str, detail: str | None = None
    ) -> str | None: ...


class TraceSink(Protocol):
    calls: dict[tuple[str, str], str]

    def bind_calls(
        self, step_id: str, calls: tuple[ToolCall, ...], registered: Iterable[str] = ()
    ) -> None: ...
    def begin_call(self, step_id: str, call_id: str) -> str | None: ...
    def update(self, identifier: str, **fields: Any) -> None: ...
    def finish(self, identifier: str, status: str = "completed", **fields: Any) -> None: ...


class RunFailure(Exception):
    def __init__(self, code: RunError):
        self.code: RunError = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class ToolResult:
    tool_call_id: str
    status: Literal["ok", "empty", "error"]
    observation_json: str = field(repr=False)


@dataclass(slots=True)
class Step:
    id: UUID
    index: int
    model_call_id: UUID
    status: StepStatus = "running"
    tool_calls: tuple[ToolCall, ...] = field(default=(), repr=False)
    tool_results: list[ToolResult] = field(default_factory=list, repr=False)


@dataclass(slots=True)
class AgentState:
    tools: HarnessTools | None = field(default=None, init=False, repr=False)
    messages: list[ChatMessage] = field(repr=False)
    steps: list[Step] = field(default_factory=list)
    continuation_token: str | None = field(default=None, repr=False)
    export_candidate: ExportCandidate | None = field(default=None, repr=False)
    database_results: dict[str, DatabaseResult] = field(default_factory=dict, repr=False)
    retail_results: dict[str, RetailQueryResult] = field(default_factory=dict, repr=False)
    latest_database_result: DatabaseResult | None = field(default=None, repr=False)
    hybrid: WorkflowSession | None = field(default=None, repr=False)
    workflow_submissions: frozenset[str] = frozenset()
    workflow_script_failure: str | None = None
    trace: TraceSink | None = field(default=None, repr=False)

    def start_step(self, index: int) -> Step:
        step = Step(id=uuid4(), index=index, model_call_id=uuid4())
        self.steps.append(step)
        return step

    def record_tool_result(self, step: Step, result: ToolResult) -> None:
        position = len(step.tool_results)
        if position >= len(step.tool_calls) or step.tool_calls[position].id != result.tool_call_id:
            raise RunFailure("internal_error")
        step.tool_results.append(result)
        self.messages.append(
            ChatMessage(
                role="tool",
                tool_call_id=result.tool_call_id,
                content=result.observation_json,
            )
        )
