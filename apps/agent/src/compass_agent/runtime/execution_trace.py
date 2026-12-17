"""Run-local public execution tree; independent from messages and tool observations."""

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from time import time
from uuid import uuid4

from compass_agent.schemas import (
    RUN_STREAM_LIMITS,
    ExecutionDisplay,
    ExecutionEnvironment,
    ExecutionOrigin,
    ExecutionSkill,
    ExecutionWorkflow,
    RunExecutionNode,
    RunExtensionPayload,
    RunProgressEvent,
    RunToolPreparation,
    StepFinished,
    StepStarted,
    StreamExtension,
    ToolCall,
    ToolFinished,
    ToolStarted,
)

ACTIVE = {"preparing", "running"}
TITLES = {
    "retail_sales": "查询零售经营数据",
    "database_query": "查询业务数据库",
    "find_workflows": "查找可复用工作流",
    "run_dynamic_workflow": "生成并运行工作流",
    "reuse_workflow": "复用已保存的工作流",
    "prepare_budget_proposal": "准备预算调整提案",
    "load_weekly_review": "加载每周经营复盘 Skill",
    "build_weekly_review": "执行每周经营复盘脚本",
    "submit_weekly_review": "提交经营复盘",
    "submit_workflow_report": "提交工作流分析结果",
    "todo_write": "更新分析计划",
    "submit_analysis": "核验并提交分析结果",
    "submit_database_result": "提交数据库查询结果",
}


def preview(value: str | None) -> str | None:
    """Bound only content already approved by the tool's public projection."""
    if value is None:
        return None
    raw = value.encode()
    return value if len(raw) <= 900 else raw[:880].decode(errors="ignore") + "\n…（摘要已截断）"


class ExecutionTrace:
    def __init__(self, emit: Callable[[RunProgressEvent], None]):
        self._emit = emit
        self.nodes: dict[str, RunExecutionNode] = {}
        self._scope: ContextVar[str | None] = ContextVar("execution_parent", default=None)
        self.steps: dict[str, str] = {}
        self.calls: dict[tuple[str, str], str] = {}
        self.preparations: dict[tuple[str, int], str] = {}
        self.active_step: str | None = None

    @property
    def parent(self) -> str | None:
        return self._scope.get() or self.steps.get(self.active_step or "")

    @contextmanager
    def scope(self, node_id: str) -> Iterator[None]:
        token = self._scope.set(node_id)
        try:
            yield
        finally:
            self._scope.reset(token)

    def start(self, kind: str, title: str, **fields) -> str:
        if len(self.nodes) >= RUN_STREAM_LIMITS["executionNodes"]:
            raise ValueError("execution node budget exceeded")
        identifier = str(uuid4())
        self._publish(
            RunExecutionNode.model_validate(
                {
                    "id": identifier,
                    "parentId": self.parent,
                    "revision": 1,
                    "kind": kind,
                    "status": "running",
                    "title": title,
                    "startedAtMs": int(time() * 1000),
                    **fields,
                }
            )
        )
        return identifier

    def update(self, identifier: str, **fields) -> None:
        previous = self.nodes[identifier]
        values = previous.model_dump(by_alias=True)
        values.update(fields)
        values["revision"] = previous.revision + 1
        if values["status"] not in ACTIVE and values["endedAtMs"] is None:
            values["endedAtMs"] = max(previous.started_at_ms, int(time() * 1000))
        self._publish(RunExecutionNode.model_validate(values))

    def finish(self, identifier: str, status: str = "completed", **fields) -> None:
        if self.nodes[identifier].status in ACTIVE:
            self.update(identifier, status=status, **fields)

    def settle(self, status: str) -> None:
        # A missing completion remains visible even when the parent Run succeeds.
        terminal = "canceled" if status == "canceled" else "incomplete"
        for identifier in reversed(self.nodes):
            self.finish(
                identifier,
                terminal,
                summary="执行已停止" if terminal == "canceled" else "执行结果未确认",
            )

    def _publish(self, node: RunExecutionNode) -> None:
        self.nodes[node.id] = node
        self._emit(
            StreamExtension(
                type="stream.extension",
                payload=RunExtensionPayload(
                    name="compass.execution.node",
                    version=1,
                    required=False,
                    data=node.model_dump(mode="json", by_alias=True, exclude_none=True),
                ),
            )
        )

    def bind_calls(self, step_id: str, calls: Sequence[ToolCall], registered=()) -> None:
        for index, call in enumerate(calls, 1):
            name = call.function.name
            identifier = self.preparations.get((step_id, index))
            if identifier is None:
                identifier = self.start(
                    "tool",
                    "准备工具调用",
                    parentId=self.steps[step_id],
                    status="preparing",
                    stepId=step_id,
                )
                self.preparations[step_id, index] = identifier
            fields: dict = {
                "toolCallId": call.id,
                "title": TITLES.get(name, "调用工具"),
                "origin": ExecutionOrigin(kind="builtin", toolName=name),
                "executor": ExecutionEnvironment(kind="service"),
            }
            if (
                name in {"run_dynamic_workflow", "reuse_workflow", "prepare_budget_proposal"}
                or name in registered
            ):
                mode = (
                    "generated"
                    if name == "run_dynamic_workflow"
                    else "fixed"
                    if name == "prepare_budget_proposal"
                    else "reused"
                )
                fields.update(kind="workflow", workflow=ExecutionWorkflow(mode=mode))
                fields["executor"] = ExecutionEnvironment(
                    kind="service" if mode == "fixed" else "quickjs",
                    runtime="Python" if mode == "fixed" else "JavaScript",
                )
            elif name in {"load_weekly_review", "build_weekly_review"}:
                fields.update(
                    kind="skill",
                    skill=ExecutionSkill(
                        name="weekly-retail-review",
                        version="1",
                        stage="load" if name == "load_weekly_review" else "script",
                    ),
                )
            self.update(identifier, **fields)
            self.calls[step_id, call.id] = identifier

    def begin_call(self, step_id: str, call_id: str) -> str | None:
        identifier = self.calls.get((step_id, call_id))
        if identifier and self.nodes[identifier].status == "preparing":
            self.update(identifier, status="running")
        return identifier

    def current_call(self, kind: str) -> str | None:
        return next(
            (
                identifier
                for (step, _), identifier in self.calls.items()
                if step == self.active_step
                and self.nodes[identifier].kind == kind
                and self.nodes[identifier].status == "running"
            ),
            None,
        )

    def emit(self, event: RunProgressEvent) -> None:
        """Keep v1 execution/file checks; project their approved data into the new tree."""
        self._emit(event)
        if isinstance(event, StepStarted):
            info = event.payload
            self.active_step = info.step_id
            self.steps[info.step_id] = self.start(
                "model",
                f"分析 · 第 {info.step_index} 轮",
                parentId=None,
                stepId=info.step_id,
                modelCallId=info.model_call_id,
                summary="正在分析任务",
                executor=ExecutionEnvironment(kind="service"),
            )
        elif isinstance(event, StepFinished):
            self.finish(
                self.steps[event.payload.step_id],
                event.payload.status,
                summary="本轮分析完成" if event.payload.status == "completed" else "本轮分析已停止",
            )
            self.active_step = None
        elif isinstance(event, ToolStarted):
            info = event.payload
            identifier = self.calls.get((info.step_id, info.tool_call_id))
            if identifier is None:
                identifier = self.start(
                    "tool",
                    "执行查询",
                    parentId=self.steps[info.step_id],
                    stepId=info.step_id,
                    toolCallId=info.tool_call_id,
                )
                self.calls[info.step_id, info.tool_call_id] = identifier
            title = TITLES.get(info.tool_kind, "检查工具请求")
            if info.params:
                title = (
                    "比较渠道实付金额"
                    if info.params.dimension == "channel"
                    else f"查询 {info.params.channel_code} 渠道商品明细"
                )
            self.update(
                identifier,
                status="running",
                title=title,
                origin=ExecutionOrigin(kind="builtin", toolName=info.tool_kind),
                executor=ExecutionEnvironment(kind="service"),
                display=ExecutionDisplay(
                    policy="preview", inputPreview=preview(info.input_preview), language="json"
                ),
            )
        elif isinstance(event, ToolFinished):
            info = event.payload
            identifier = self.calls[info.step_id, info.tool_call_id]
            display = self.nodes[identifier].display.model_copy(
                update={"output_preview": preview(info.result_preview)}
            )
            self.finish(
                identifier,
                {"ok": "completed", "empty": "empty", "error": "failed"}[info.status],
                summary=f"返回 {info.row_count} 条记录"
                if info.status != "error"
                else "工具调用未完成",
                display=display,
            )
        elif isinstance(event, StreamExtension):
            if event.payload.name == "compass.tool.preparation":
                info = RunToolPreparation.model_validate(event.payload.data)
                if (
                    info.status == "preparing"
                    and (info.step_id, info.tool_index) not in self.preparations
                ):
                    self.preparations[info.step_id, info.tool_index] = self.start(
                        "tool",
                        f"准备工具调用 {info.tool_index}",
                        parentId=self.steps[info.step_id],
                        status="preparing",
                        stepId=info.step_id,
                        summary="正在生成调用参数",
                    )
