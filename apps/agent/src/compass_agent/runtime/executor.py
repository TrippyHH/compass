"""顺序 ReAct 执行器：在同一循环中支持直接行动与受控 Todo 规划。

每个 Step 一次逻辑模型调用；模型返回的一批 ToolCall 顺序执行并把结果按原
调用 ID 回填。计划、验证、预算与停止由 `ControlledRun` 协调，这里只负责
编排、派发与终态提交。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4, uuid5

from compass_agent.llm import capabilities as capability_rules
from compass_agent.llm.policy import LogicalPolicy
from compass_agent.models.errors import ModelError
from compass_agent.routing.service import RoutingService, SelectedRoute
from compass_agent.schemas import (
    AnalysisConstraints,
    AnalysisFile,
    AnalysisFileNone,
    AnalysisFileUnavailable,
    ArtifactView,
    BudgetUpdated,
    BudgetView,
    ChatMessage,
    GenerateInput,
    MainModelSelection,
    ProductRow,
    RunApprovalView,
    RunCleanupUnconfirmed,
    RunCompleted,
    RunFailed,
    RunHandoff,
    RunPacketEvent,
    RunStepStarted,
    RunToolFinished,
    RunToolStarted,
    RunWaiting,
    StrictModel,
    TenantScope,
    ToolCall,
    TrustedContext,
    VerifiedClaimView,
    VerifiedStepView,
)
from compass_agent.settings import TenantRunLimits, get_settings
from compass_agent.tools.artifacts import ArtifactStore
from compass_agent.tools.contracts import (
    ApprovalRequired,
    ToolEffectUnconfirmed,
    ToolInvocation,
    ToolRejected,
)
from compass_agent.tools.runtime import build_tool_runtime
from compass_agent.workflows.profiles import (
    direct_budget_intent,
    parse_periods,
    weekly_intent,
)
from compass_agent.workflows.service import HybridWorkflows, WorkflowFlowError

from . import adhoc, artifact, retail
from . import context as context_module
from .budget import AutonomyBudget, BudgetExhausted, BudgetLimits
from .control import ExecutionTimeout, RunControl, RunStopped
from .controlled_run import (
    BUSINESS_TOOLS,
    SUBMIT_TOOL,
    TODO_TOOL,
    ControlledRun,
    Observation,
)
from .plan import ExecutionPlan, PlanSnapshot
from .stop_policy import StopConfig, StopDecision, StopPolicy, StopProgress
from .verifier import (
    StepRecord,
    VerificationLayer,
    VerificationResult,
    VerificationTarget,
    Verifier,
)

MAX_REPLY_CHARS = 32_768
_LOG = logging.getLogger(__name__)
MAX_CALLS_PER_STEP = 6
TOOL_ARGUMENT_PREVIEW = 2048
TOOL_RESULT_PREVIEW = 1024

ERROR_LABELS = {
    "context_limit": "当前对话超出上下文上限，请新建对话后重试。",
    "step_limit": "本次分析超过最大轮次，已停止。",
    "run_timeout": "本次分析已超过执行期限。",
    "execution_timeout": "单次模型或工具执行超时，本次分析已停止。",
    "model_timeout": "模型调用超时，本次分析未完成。",
    "tool_unavailable": "零售数据查询当前不可用。",
    "internal_error": "本次分析未能完成，请稍后重试。",
    "record_write_failed": "调用结果可能已产生，请按调用 ID 核对。",
    "response_too_large": "本次回答超过长度上限，未提交结果。",
    "empty_output": "模型没有返回有效回答。",
    "provider_protocol_error": "模型没有按协议返回工具调用，请更换支持工具调用的模型。",
    "step_budget_exhausted": "本次分析超过最大轮次，已停止。",
    "tool_budget_exhausted": "本次分析超过工具调用上限，已停止。",
    "token_budget_exhausted": "本次分析超过 Token 上限，已停止。",
    "cost_budget_exhausted": "本次分析超过费用上限，已停止。",
    "consecutive_failures": "连续执行失败，本次分析已停止。",
    "repeated_call": "检测到重复调用，本次分析已停止。",
    "no_progress": "连续多步没有进展，本次分析已停止。",
    "unverified_conclusion": "关键结论未通过核验，本次分析未提交结果。",
    "manual_review": "本次分析需要人工介入，已交还控制权。",
}

Emit = Callable[[RunPacketEvent], Awaitable[None]]

# 部分模型会把工具调用写成正文 HTML/XML 标记；这类文本不能当作最终回答提交。
_TOOL_CALL_TEXT = re.compile(r"<tool_call\b", re.IGNORECASE)


def message_for(code: str) -> str:
    return ERROR_LABELS.get(code, "本次分析未能完成，请稍后重试。")


@dataclass(frozen=True, slots=True)
class RunCommand:
    """一次请求的输入；history 只包含当前页已完成的问答对。"""

    request_id: UUID
    question: str
    history: tuple[tuple[str, str], ...]
    selection: MainModelSelection
    constraints: AnalysisConstraints = field(default_factory=AnalysisConstraints)
    showcase: str | None = None


@dataclass(slots=True)
class ToolResult:
    """一次工具调用的有界观察结果；`tool_call_id` 必须与模型原调用一致。"""

    tool_call_id: str
    status: Literal["ok", "empty", "error"]
    observation: str
    error_code: str | None = None


@dataclass(slots=True)
class Step:
    """Run 内的一次推进：一次逻辑模型调用 + 零到多条工具调用。"""

    index: int
    id: UUID = field(default_factory=uuid4)
    model_call_id: UUID = field(default_factory=uuid4)
    status: Literal["running", "completed", "failed"] = "running"
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)


@dataclass(slots=True)
class AgentState:
    """当前 Run 私有的模型消息、Step、续接 token 与导出候选。"""

    messages: list[ChatMessage]
    steps: list[Step] = field(default_factory=list)
    continuation_token: str | None = None
    export: artifact.ExportCandidate | None = None
    last_answer: str | None = None
    artifact_store: ArtifactStore = field(default_factory=ArtifactStore)

    def start_step(self, run_id: UUID) -> Step:
        index = len(self.steps) + 1
        # 接管后重试同一轮应沿用逻辑步骤编号，模型调用编号仍逐次生成。
        step = Step(index=index, id=uuid5(run_id, f"step:{index}"))
        self.steps.append(step)
        return step

    def record_tool_result(self, step: Step, call: ToolCall, result: ToolResult) -> None:
        step.tool_results.append(result)
        self.messages.append(
            ChatMessage(role="tool", tool_call_id=result.tool_call_id, content=result.observation)
        )


class VerificationCheckpoint(StrictModel):
    target: VerificationTarget
    status: Literal["ok", "failed"]
    layer: VerificationLayer | None
    reason: str
    reason_code: str | None
    claims: tuple[VerifiedClaimView, ...]


class ExecutorCheckpoint(StrictModel):
    """一轮模型及其工具都已结束时的状态，不包含 Provider 凭据。"""

    schema_version: Literal[1] = 1
    run_id: UUID
    provider_id: UUID
    binding_version: int
    off_topic: bool
    tools_enabled: bool
    retail_binding: retail.RetailBinding | None
    messages: list[ChatMessage]
    steps: list[Step]
    continuation_token: str | None
    export: artifact.ExportCandidate | None
    last_answer: str | None
    artifacts: list[ArtifactView]
    plan: PlanSnapshot
    plan_history: list[PlanSnapshot]
    budget: BudgetView
    stop: StopProgress
    sources: dict[str, retail.RetailQueryResult]
    records: dict[str, list[StepRecord]]
    verified_steps: list[VerifiedStepView]
    verification: VerificationCheckpoint | None

    def restore(self, state: AgentState, controlled: ControlledRun) -> None:
        if self.budget.steps_used != len(self.steps) or any(
            step.index != index or step.status != "completed"
            for index, step in enumerate(self.steps, 1)
        ):
            raise ValueError("checkpoint must end on a completed step")
        state.messages = list(self.messages)
        state.steps = list(self.steps)
        state.continuation_token = self.continuation_token
        state.export = self.export
        state.last_answer = self.last_answer
        state.artifact_store = ArtifactStore.restore(self.artifacts)
        controlled.plan = ExecutionPlan.restore(self.plan, self.plan_history)
        controlled.budget.restore(self.budget)
        controlled.stop.restore(self.stop)
        controlled.sources = dict(self.sources)
        controlled.records = {key: list(items) for key, items in self.records.items()}
        controlled.verified_steps = list(self.verified_steps)
        if self.verification is not None:
            saved = self.verification
            controlled.last_verification = VerificationResult(
                saved.target,
                saved.status,
                saved.layer,
                saved.reason,
                saved.reason_code,
                saved.claims,
            )


CheckpointWriter = Callable[[ExecutorCheckpoint], Awaitable[None]]


class CheckpointWriteError(Exception):
    """检查点提交失败时停止执行，由调度器决定后续处理。"""


class RunAbort(Exception):
    """执行器内部用于终止循环并提交指定终态。"""

    def __init__(
        self, result: RunCompleted | RunFailed | RunHandoff | RunWaiting | RunCleanupUnconfirmed
    ) -> None:
        self.result = result
        super().__init__(getattr(result, "status", "failed"))


class AgentExecutor:
    """按请求装配的执行器；外部模型、Retail 查询与临时查数均可注入。"""

    def __init__(
        self,
        *,
        definition: context_module.AgentDefinition,
        models: Any,
        routing: RoutingService,
        retail_service: retail.RetailService,
        route_selector: Callable[..., Awaitable[SelectedRoute]] | None = None,
        retail_query: Callable[..., Awaitable[retail.RetailQueryResult]] | None = None,
        adhoc_service: adhoc.AdhocQueryService | None = None,
        budget_limits: BudgetLimits | None = None,
        tenant_limits: dict[UUID, TenantRunLimits] | None = None,
        stop_config: StopConfig | None = None,
        execution_timeout: float = 45.0,
        workflows: HybridWorkflows | None = None,
        tool_registry: Any | None = None,
    ) -> None:
        self.definition = definition
        self.models = models
        self.routing = routing
        self.retail = retail_service
        self._select = route_selector or routing.select_route
        self._query_retail = retail_query or retail_service.query
        self.adhoc = adhoc_service or adhoc.AdhocQueryService(retail_service)
        self.budget_limits = budget_limits or BudgetLimits()
        self.tenant_limits = tenant_limits or {}
        self.stop_config = stop_config or StopConfig()
        self.execution_timeout = max(1.0, execution_timeout)
        self.workflows = workflows
        if tool_registry is None:
            tool_registry, self.tool_dispatcher = build_tool_runtime()
        else:
            from compass_agent.tools.dispatcher import ToolDispatcher

            self.tool_dispatcher = ToolDispatcher(tool_registry)
        self.tool_registry = tool_registry

    async def run(
        self,
        command: RunCommand,
        context: TrustedContext,
        control: RunControl,
        emit: Emit,
        observation: Any | None = None,
        *,
        checkpoint: ExecutorCheckpoint | None = None,
        save_checkpoint: CheckpointWriter | None = None,
    ) -> Any:
        """执行一个 Run，并保证任何异常路径都收口为唯一终态。"""

        try:
            return await self._run(
                command, context, control, emit, observation, checkpoint, save_checkpoint
            )
        except CheckpointWriteError:
            raise
        except RunAbort as exc:
            return control.commit(exc.result)
        except RunStopped:
            return control.commit(RunFailed(error_code="canceled", message="本次分析已终止。"))
        except asyncio.CancelledError:
            return control.commit(RunFailed(error_code="canceled", message="本次分析已终止。"))
        except TimeoutError:
            return control.commit(
                RunFailed(error_code="run_timeout", message=message_for("run_timeout"))
            )
        except ModelError as exc:
            return control.commit(RunFailed(error_code=exc.code, message=exc.message))
        except BudgetExhausted as exc:
            return control.commit(
                RunFailed(
                    error_code=exc.code,
                    message=message_for(exc.code),
                    stop_reason=exc.code,
                )
            )
        except Exception:
            return control.commit(
                RunFailed(error_code="internal_error", message=message_for("internal_error"))
            )

    async def _run(
        self,
        command: RunCommand,
        context: TrustedContext,
        control: RunControl,
        emit: Emit,
        observation: Any | None,
        checkpoint: ExecutorCheckpoint | None,
        save_checkpoint: CheckpointWriter | None,
    ) -> Any:
        plan_required = command.constraints.plan == "required" or context_module.plan_request(
            command.question
        )
        initial = context_module.initial_messages(
            self.definition,
            question=command.question,
            history=list(command.history),
            off_topic=False,
            plan_required=plan_required,
        )
        if context_module.context_bytes(initial) > context_module.MAX_INPUT_BYTES:
            return control.commit(
                RunFailed(error_code="context_limit", message=message_for("context_limit"))
            )
        try:
            hybrid = (
                await self._run_hybrid(command, context, control, emit)
                if checkpoint is None
                else None
            )
            if hybrid is not None:
                return hybrid
        except RunStopped:
            raise
        except WorkflowFlowError as exc:
            return control.commit(RunFailed(error_code=exc.code, message=exc.message))
        except Exception:
            return control.commit(
                RunFailed(error_code="internal_error", message=message_for("internal_error"))
            )
        try:
            if checkpoint is None:
                selected = await control.perform(
                    lambda: self._select(
                        call_id=command.request_id,
                        input_value=GenerateInput(messages=initial),
                        selection=command.selection,
                        context=context,
                        observation=observation,
                    )
                )
                provider_state, off_topic = selected.state, selected.off_topic
            else:
                # 已完成的分类不再执行，从当前配置加载原先绑定的模型。
                provider_state = await control.perform(
                    lambda: asyncio.to_thread(
                        self.models.repository.provider, checkpoint.provider_id
                    )
                )
                off_topic = checkpoint.off_topic
        except RunStopped:
            raise
        except ModelError as exc:
            return control.commit(RunFailed(error_code=exc.code, message=exc.message))

        binding = self.retail.binding_for(context)
        model_spec = self.models.spec_for(provider_state)
        capabilities = capability_rules.resolve(model_spec)
        tools_enabled = (
            binding is not None and not off_topic and capabilities.tools.state == "supported"
        )
        stream = capabilities.stream.state == "supported"
        initial = context_module.initial_messages(
            self.definition,
            question=command.question,
            history=list(command.history),
            off_topic=off_topic,
            tools_available=tools_enabled,
            plan_required=plan_required and tools_enabled,
        )
        state = AgentState(messages=initial)
        tools = self.definition.autonomy_tools() if tools_enabled else []
        if tools_enabled:
            tools = tools + self.tool_registry.definitions()

        # 租户配置只能收紧服务级预算，恢复后继续使用已结算的用量。
        scope = context.scope
        tenant = self.tenant_limits.get(scope.tenant_id) if isinstance(scope, TenantScope) else None
        tokens = self.budget_limits.max_tokens
        cost = self.budget_limits.max_cost_micros
        if tenant is not None:
            if tenant.run_tokens is not None:
                tokens = min(tokens, tenant.run_tokens)
            if tenant.run_cost_micros is not None:
                cost = min(cost, tenant.run_cost_micros)
        limits = BudgetLimits(
            max_steps=command.constraints.max_steps,
            max_tool_calls=self.budget_limits.max_tool_calls,
            max_tokens=tokens,
            max_cost_micros=cost,
            micros_per_1k_tokens=self.budget_limits.micros_per_1k_tokens,
            default_max_tokens=self.budget_limits.default_max_tokens,
        )
        controlled = ControlledRun(
            plan=ExecutionPlan(),
            budget=AutonomyBudget(limits),
            stop=StopPolicy(self.stop_config),
            verifier=Verifier(),
            emit=emit,
        )
        if checkpoint is not None:
            if (
                checkpoint.run_id != control.id
                or checkpoint.provider_id != provider_state.id
                or checkpoint.binding_version != model_spec.binding_version
                or checkpoint.tools_enabled != tools_enabled
                or checkpoint.retail_binding != binding
            ):
                return control.commit(
                    RunFailed(
                        error_code="checkpoint_binding_changed",
                        message="运行配置已变化，无法恢复。",
                    )
                )
            checkpoint.restore(state, controlled)

        async def persist_completed_step() -> None:
            if save_checkpoint is None:
                return
            verification = controlled.last_verification
            snapshot = ExecutorCheckpoint(
                run_id=control.id,
                provider_id=provider_state.id,
                binding_version=model_spec.binding_version,
                off_topic=off_topic,
                tools_enabled=tools_enabled,
                retail_binding=binding,
                messages=list(state.messages),
                steps=list(state.steps),
                continuation_token=state.continuation_token,
                export=state.export,
                last_answer=state.last_answer,
                artifacts=state.artifact_store.views(),
                plan=controlled.plan.snapshot(),
                plan_history=controlled.plan.history(),
                budget=controlled.budget.snapshot(),
                stop=controlled.stop.snapshot(),
                sources=dict(controlled.sources),
                records={key: list(items) for key, items in controlled.records.items()},
                verified_steps=list(controlled.verified_steps),
                verification=(
                    VerificationCheckpoint(
                        target=verification.target,
                        status=verification.status,
                        layer=verification.layer,
                        reason=verification.reason,
                        reason_code=verification.reason_code,
                        claims=verification.claims,
                    )
                    if verification is not None
                    else None
                ),
            )
            try:
                await save_checkpoint(snapshot)
            except Exception as exc:
                raise CheckpointWriteError() from exc

        while True:
            control.ensure()
            decision = controlled.stop.before_step()
            if decision is not None:
                raise RunAbort(self._stop_result(controlled, decision, state))
            try:
                controlled.budget.admit_step()
            except BudgetExhausted as exc:
                raise RunAbort(self._budget_result(controlled, exc)) from exc
            controlled.stop.begin_step()
            step = state.start_step(control.id)
            await _safe_emit(
                emit,
                RunStepStarted(step_id=step.id, index=step.index, model_call_id=step.model_call_id),
            )
            generate = self._generate(state, tools, stream)
            reservation = None
            try:
                reservation = controlled.budget.reserve_model(
                    len(generate.model_dump_json().encode("utf-8"))
                )
            except BudgetExhausted as exc:
                raise RunAbort(self._budget_result(controlled, exc)) from exc
            policy = LogicalPolicy(
                max_attempts=2,
                attempt_timeout_s=max(1.0, min(180.0, control.remaining_seconds())),
            )

            async def invoke(
                step_id: UUID = step.model_call_id,
                payload: GenerateInput = generate,
                logical: LogicalPolicy = policy,
            ) -> Any:
                prepared = await self.models.prepare(
                    step_id,
                    provider_state.id,
                    payload,
                    context,
                    deadline_at=datetime.now(UTC)
                    + timedelta(seconds=min(180.0, control.remaining_seconds())),
                    logical_policy=logical,
                    observation=observation,
                    stage="inference",
                    capability_mode="agent_dispatch",
                )
                return await self.models.run(prepared, logical_policy=logical)

            try:
                response = await control.perform(invoke, timeout=self.execution_timeout)
            except ExecutionTimeout as exc:
                # 超时可能已产生上游消耗；按缺失用量保留预留，避免少计。
                controlled.budget.settle_model(reservation, None)
                step.status = "failed"
                raise RunAbort(
                    controlled.failure(
                        "execution_timeout",
                        message_for("execution_timeout"),
                        stop_reason="execution_timeout",
                    )
                ) from exc
            except RunStopped:
                if reservation is not None:
                    controlled.budget.release_model(reservation)
                step.status = "failed"
                raise
            except ModelError as exc:
                if reservation is not None:
                    controlled.budget.release_model(reservation)
                step.status = "failed"
                return control.commit(RunFailed(error_code=exc.code, message=exc.message))

            controlled.budget.settle_model(reservation, getattr(response, "usage", None))
            await _safe_emit(emit, BudgetUpdated(budget=controlled.budget.snapshot()))

            if response.status != "completed":
                step.status = "failed"
                code = response.error_code or "model_failed"
                return control.commit(RunFailed(error_code=code, message=message_for(code)))

            calls = list(response.tool_calls)
            if response.finish_reason == "tool_calls" and calls:
                if len(calls) > MAX_CALLS_PER_STEP:
                    step.status = "failed"
                    return control.commit(
                        RunFailed(
                            error_code="provider_protocol_error",
                            message=message_for("internal_error"),
                        )
                    )
                step.tool_calls = calls
                state.messages.append(
                    ChatMessage(
                        role="assistant",
                        content=response.text or None,
                        tool_calls=calls,
                    )
                )
                for call in calls:
                    control.ensure()
                    pending = controlled.consume_stop()
                    if pending is not None:
                        raise RunAbort(self._stop_result(controlled, pending, state))
                    await self._dispatch(
                        call=call,
                        step=step,
                        state=state,
                        binding=binding,
                        tools_enabled=tools_enabled,
                        plan_required=plan_required and tools_enabled,
                        context=context,
                        control=control,
                        controlled=controlled,
                        emit=emit,
                    )
                    pending = controlled.consume_stop()
                    if pending is not None:
                        raise RunAbort(self._stop_result(controlled, pending, state))
                state.continuation_token = response.continuation_token
                step.status = "completed"
                await persist_completed_step()
                continue

            answer = (response.text or "").strip()
            if _TOOL_CALL_TEXT.search(answer):
                step.status = "failed"
                return control.commit(
                    RunFailed(
                        error_code="provider_protocol_error",
                        message=(
                            "模型返回了工具调用文本，但本次运行未挂载零售工具。"
                            if not tools_enabled
                            else "模型未按协议返回结构化工具调用。"
                        ),
                    )
                )
            if not answer:
                step.status = "failed"
                return control.commit(
                    RunFailed(error_code="empty_output", message=message_for("empty_output"))
                )
            if len(answer) > MAX_REPLY_CHARS:
                step.status = "failed"
                return control.commit(
                    RunFailed(
                        error_code="response_too_large",
                        message=message_for("response_too_large"),
                    )
                )
            state.last_answer = answer
            verification = controlled.verify_plain(answer)
            if not verification.ok:
                controlled.record_verification(verification)
                await controlled.emit_verification(verification)
                state.messages.append(ChatMessage(role="assistant", content=answer))
                state.messages.append(
                    ChatMessage(
                        role="user",
                        content=(
                            "你的回答包含需要核对的金额或比例。请调用 submit_analysis，"
                            "在 claims 中声明金额或排名，并用 sourceQueryIds 指向本次 Run 的 "
                            "retail_sales 调用 ID；不要直接重复未经核对的数字。"
                        ),
                    )
                )
                state.continuation_token = response.continuation_token
                step.status = "completed"
                pending = controlled.consume_stop()
                if pending is not None:
                    raise RunAbort(self._stop_result(controlled, pending, state))
                await persist_completed_step()
                continue
            step.status = "completed"
            extra = controlled.terminal_extra()
            return control.commit(
                RunCompleted(
                    final_answer=answer,
                    file=_file(control.id, state),
                    plan=extra["plan"],
                    budget=extra["budget"],
                    products=_products(state),
                    verified=extra["verified"],
                    artifacts=state.artifact_store.views(),
                )
            )

    async def _run_hybrid(
        self,
        command: RunCommand,
        context: TrustedContext,
        control: RunControl,
        emit: Emit,
    ) -> Any | None:
        workflows = self.workflows
        if workflows is None:
            return None
        showcase = command.showcase
        if showcase is None:
            if direct_budget_intent(command.question):
                showcase = "budget_proposal"
            elif weekly_intent(command.question):
                showcase = "weekly_review"
            elif (
                all(marker in command.question for marker in ("渠道", "商品", "复核"))
                and workflows.find_asset(context) is not None
            ):
                showcase = "dynamic_workflow"
        if showcase is None:
            return None
        try:
            periods = parse_periods(command.question)
        except ValueError:
            return control.commit(
                RunFailed(
                    error_code="invalid_period",
                    message="问题中的日期范围无法解析，请使用 YYYY-MM-DD。",
                    stop_reason="invalid_period",
                )
            )

        async def run() -> Any:
            if showcase == "budget_proposal":
                return await workflows.run_budget(context, control, periods, emit=emit)
            if showcase == "weekly_review":
                return await workflows.run_weekly(context, control, periods, emit=emit)
            return await workflows.run_dynamic(
                context,
                control,
                periods,
                asset=workflows.find_asset(context),
                emit=emit,
            )

        try:
            outcome = await control.perform(
                run, timeout=min(180.0, max(30.0, control.remaining_seconds()))
            )
        except WorkflowFlowError as exc:
            return control.commit(
                RunFailed(error_code=exc.code, message=exc.message, stop_reason=exc.code)
            )
        except ExecutionTimeout:
            return control.commit(
                RunFailed(
                    error_code="execution_timeout",
                    message=message_for("execution_timeout"),
                    stop_reason="execution_timeout",
                )
            )
        except Exception as exc:
            _LOG.exception("hybrid workflow failed")
            return control.commit(
                RunFailed(
                    error_code="workflow_failed",
                    message=f"工作流启动失败（{type(exc).__name__}），请检查 Agent 运行日志。",
                    stop_reason="workflow_failed",
                )
            )
        if outcome.proposal is not None and outcome.wait_id is not None:
            return control.commit(
                RunWaiting(
                    run_id=control.id,
                    wait_id=outcome.wait_id,
                    proposal=outcome.proposal,
                )
            )
        return control.commit(
            RunCompleted(
                final_answer=outcome.report,
                file=AnalysisFileNone(),
                workflow=outcome.workflow,
                draft=outcome.draft,
            )
        )

    # -- 工具分派 ---------------------------------------------------------

    async def _dispatch(
        self,
        *,
        call: ToolCall,
        step: Step,
        state: AgentState,
        binding: retail.RetailBinding | None,
        tools_enabled: bool,
        plan_required: bool,
        context: TrustedContext,
        control: RunControl,
        controlled: ControlledRun,
        emit: Emit,
    ) -> None:
        name = call.function.name
        if name in self.tool_registry.names:
            await self._dispatch_registered(
                call=call,
                step=step,
                state=state,
                context=context,
                control=control,
                controlled=controlled,
                emit=emit,
            )
            return
        if name in {TODO_TOOL, SUBMIT_TOOL}:
            await _safe_emit(
                emit,
                RunToolStarted(
                    step_id=step.id,
                    tool_call_id=call.id,
                    tool_name=name,
                    summary="更新计划" if name == TODO_TOOL else "提交关键结论",
                    arguments=_preview(call.function.arguments, TOOL_ARGUMENT_PREVIEW),
                ),
            )
        if name == TODO_TOOL:
            await self._run_controlled(
                call,
                step,
                state,
                controlled,
                emit,
                await controlled.handle_todo(call, step=step.index),
            )
            return
        if name == SUBMIT_TOOL:
            obs = await controlled.handle_submit(call)
            if obs.conclusion is not None:
                await self._emit_tool(
                    emit, step, call, "ok", "关键结论已通过核验。", preview=obs.observation
                )
                extra = controlled.terminal_extra()
                raise RunAbort(
                    RunCompleted(
                        final_answer=obs.conclusion.conclusion,
                        file=_file(control.id, state),
                        plan=extra["plan"],
                        budget=extra["budget"],
                        products=_products(state),
                        verified=list(obs.conclusion.claims),
                        artifacts=state.artifact_store.views(),
                    )
                )
            await self._run_controlled(call, step, state, controlled, emit, obs)
            return

        blocked = controlled.business_block(plan_required=plan_required)
        if blocked is not None:
            code, message = blocked
            observation = _error_observation(name, code, message)
            await self._emit_tool(
                emit, step, call, "error", message, code=code, preview=observation
            )
            state.record_tool_result(step, call, ToolResult(call.id, "error", observation, code))
            # 计划/参数层面的拒绝交给 no_progress 兜底，不直接计为执行失败。
            return

        signature = call.function.arguments
        decision = controlled.stop.check_call(name, signature)
        if decision is not None:
            observation = _error_observation(name, "repeated_call", decision.message)
            await self._emit_tool(
                emit,
                step,
                call,
                "error",
                decision.message,
                code="repeated_call",
                preview=observation,
            )
            state.record_tool_result(
                step, call, ToolResult(call.id, "error", observation, "repeated_call")
            )
            controlled.pending_stop = decision
            return

        if name not in BUSINESS_TOOLS:
            observation = _error_observation(name, "unknown_tool", "只支持已注册的只读工具。")
            await self._emit_tool(
                emit, step, call, "error", "未知工具", code="unknown_tool", preview=observation
            )
            state.record_tool_result(
                step, call, ToolResult(call.id, "error", observation, "unknown_tool")
            )
            return

        if name == "retail_sales":
            await self._run_retail(
                call, step, state, binding, tools_enabled, context, control, controlled, emit
            )
            return
        if name == context_module.CATALOG_TOOL_NAME:
            await self._run_catalog(call, step, state, context, control, controlled, emit)
            return
        await self._run_sql(call, step, state, context, control, controlled, emit)

    async def _dispatch_registered(
        self,
        *,
        call: ToolCall,
        step: Step,
        state: AgentState,
        context: TrustedContext,
        control: RunControl,
        controlled: ControlledRun,
        emit: Emit,
    ) -> None:
        summary = "Python 分析" if call.function.name == "python_analysis" else call.function.name
        await _safe_emit(
            emit,
            RunToolStarted(
                step_id=step.id,
                tool_call_id=call.id,
                tool_name=call.function.name,
                summary=summary,
                arguments=_preview(call.function.arguments, TOOL_ARGUMENT_PREVIEW),
            ),
        )
        invocation = ToolInvocation(
            run_id=control.id,
            step_id=step.id,
            tool_call_id=call.id,
            context=context,
            control=control,
            budget=controlled.budget,
            artifacts=state.artifact_store,
        )
        try:
            outcome = await self.tool_dispatcher.dispatch(call, invocation)
        except BudgetExhausted as exc:
            raise RunAbort(self._budget_result(controlled, exc)) from exc
        except ApprovalRequired as exc:
            proposal = exc.proposal
            raise RunAbort(
                RunWaiting(
                    run_id=control.id,
                    wait_id=proposal.approval_id,
                    approval=RunApprovalView(
                        approval_id=proposal.approval_id,
                        tool_name=proposal.tool_name,
                        effect=proposal.effect,
                        arguments_preview=proposal.arguments_preview,
                        reason=proposal.reason,
                    ),
                    message="等待人工批准后执行",
                )
            ) from exc
        except ToolEffectUnconfirmed as exc:
            raise RunAbort(
                RunCleanupUnconfirmed(
                    error_code="tool_effect_unconfirmed",
                    action_id=exc.action_id,
                    message=f"动作 {exc.action_id} 的结果待核对。",
                )
            ) from exc
        except ToolRejected as exc:
            observation = json.dumps(
                {
                    "tool": call.function.name,
                    "status": "error",
                    "errorCode": exc.code,
                    "message": exc.message[:400],
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
            await self._emit_tool(
                emit, step, call, "error", exc.message, code=exc.code, preview=observation
            )
            state.record_tool_result(
                step, call, ToolResult(call.id, "error", observation, exc.code)
            )
            decision = controlled.stop.record_failure(f"{call.function.name}: {exc.message}")
            if decision is not None:
                controlled.pending_stop = decision
            return
        payload = {
            "tool": call.function.name,
            "status": outcome.status,
            "data": outcome.data,
            "artifacts": [
                item.model_dump(mode="json", exclude={"content_base64"})
                for item in outcome.artifacts
            ],
            "errorCode": outcome.error_code,
        }
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))[:8192]
        status: Literal["ok", "empty", "error"] = outcome.status
        state.record_tool_result(step, call, ToolResult(call.id, status, text, outcome.error_code))
        await self._emit_tool(
            emit,
            step,
            call,
            status,
            f"{summary}完成" if status == "ok" else summary,
            code=outcome.error_code,
            preview=text,
        )
        decision = controlled.stop.record_call(
            call.function.name,
            call.function.arguments,
            ok=status != "error",
            reason=outcome.error_code or "工具执行失败",
        )
        if decision is not None:
            controlled.pending_stop = decision

    async def _run_controlled(
        self,
        call: ToolCall,
        step: Step,
        state: AgentState,
        controlled: ControlledRun,
        emit: Emit,
        observation: Observation,
    ) -> None:
        status: Literal["ok", "empty", "error"] = "ok" if observation.status == "ok" else "error"
        await self._emit_tool(
            emit,
            step,
            call,
            status,
            _tool_summary(call.function.name, observation),
            code=observation.error_code,
            preview=observation.observation,
        )
        state.record_tool_result(
            step,
            call,
            ToolResult(call.id, status, observation.observation, observation.error_code),
        )

    async def _run_retail(
        self,
        call: ToolCall,
        step: Step,
        state: AgentState,
        binding: retail.RetailBinding | None,
        tools_enabled: bool,
        context: TrustedContext,
        control: RunControl,
        controlled: ControlledRun,
        emit: Emit,
    ) -> None:
        prepared = None
        error: retail.RetailToolError | None = None
        try:
            prepared = retail.prepare_retail_call(call, binding if tools_enabled else None)
        except retail.RetailToolError as exc:
            error = exc
        await _safe_emit(
            emit,
            RunToolStarted(
                step_id=step.id,
                tool_call_id=call.id,
                tool_name=call.function.name,
                summary=_summary(prepared.params) if prepared is not None else "零售查询",
                arguments=_preview(call.function.arguments, TOOL_ARGUMENT_PREVIEW),
            ),
        )
        if prepared is None:
            assert error is not None
            observation = retail.error_observation(error.code)
            state.record_tool_result(
                step, call, ToolResult(call.id, "error", observation, error.code)
            )
            await _safe_emit(
                emit,
                RunToolFinished(
                    step_id=step.id,
                    tool_call_id=call.id,
                    status="error",
                    summary=f"查询未执行（{error.code}）。",
                    error_code=error.code,
                    preview=observation,
                ),
            )
            return
        try:
            controlled.budget.admit_tool()
        except BudgetExhausted as exc:
            raise RunAbort(self._budget_result(controlled, exc)) from exc
        try:
            result = await control.perform(
                lambda: self._query_retail(prepared, control), timeout=self.execution_timeout
            )
        except ExecutionTimeout as exc:
            controlled.pending_stop = StopDecision(
                "execution_timeout", message_for("execution_timeout")
            )
            raise RunAbort(
                controlled.failure(
                    "execution_timeout",
                    message_for("execution_timeout"),
                    stop_reason="execution_timeout",
                )
            ) from exc
        if not control.cleanup_confirmed:
            raise RunStopped("cleanup")
        observation = retail.observation_payload(result, call.id)
        state.record_tool_result(
            step,
            call,
            ToolResult(call.id, result.status, observation, result.error_code),
        )
        controlled.register_query(call, result)
        controlled.note_result(call.id, call.function.name, result.status)
        if result.dimension == "product" and result.status == "ok":
            state.export = artifact.ExportCandidate(
                step_id=step.id, tool_call_id=call.id, result=result
            )
        await _safe_emit(
            emit,
            RunToolFinished(
                step_id=step.id,
                tool_call_id=call.id,
                status=result.status,
                summary=retail.safe_summary(result),
                error_code=result.error_code,
                preview=_preview(observation, TOOL_RESULT_PREVIEW),
            ),
        )
        decision = controlled.stop.record_call(
            call.function.name,
            call.function.arguments,
            ok=result.status != "error",
            reason=result.error_code or f"{call.function.name} 查询失败",
        )
        if decision is not None:
            controlled.pending_stop = decision

    async def _run_catalog(
        self,
        call: ToolCall,
        step: Step,
        state: AgentState,
        context: TrustedContext,
        control: RunControl,
        controlled: ControlledRun,
        emit: Emit,
    ) -> None:
        await _safe_emit(
            emit,
            RunToolStarted(
                step_id=step.id,
                tool_call_id=call.id,
                tool_name=call.function.name,
                summary="授权目录",
                arguments=_preview(call.function.arguments, TOOL_ARGUMENT_PREVIEW),
            ),
        )
        try:
            self.adhoc.binding_for(context)
            try:
                controlled.budget.admit_tool()
            except BudgetExhausted as exc:
                raise RunAbort(self._budget_result(controlled, exc)) from exc
            catalog = await control.perform(
                lambda: self.adhoc.catalog(context), timeout=self.execution_timeout
            )
            observation = _catalog_observation(catalog)
            status: Literal["ok", "empty", "error"] = "ok" if catalog.tables else "empty"
            summary = f"授权目录：{len(catalog.tables)} 张表"
            code = None
        except ExecutionTimeout as exc:
            raise RunAbort(
                controlled.failure(
                    "execution_timeout",
                    message_for("execution_timeout"),
                    stop_reason="execution_timeout",
                )
            ) from exc
        except adhoc.AdhocError as exc:
            observation = _error_observation(call.function.name, exc.code, exc.message)
            status = "error"
            summary = exc.message
            code = exc.code
        state.record_tool_result(step, call, ToolResult(call.id, status, observation, code))
        controlled.note_result(call.id, call.function.name, status)
        await _safe_emit(
            emit,
            RunToolFinished(
                step_id=step.id,
                tool_call_id=call.id,
                status=status,
                summary=summary,
                error_code=code,
                preview=_preview(observation, TOOL_RESULT_PREVIEW),
            ),
        )
        _record_ad_hoc(controlled, call, status, code)

    async def _run_sql(
        self,
        call: ToolCall,
        step: Step,
        state: AgentState,
        context: TrustedContext,
        control: RunControl,
        controlled: ControlledRun,
        emit: Emit,
    ) -> None:
        await _safe_emit(
            emit,
            RunToolStarted(
                step_id=step.id,
                tool_call_id=call.id,
                tool_name=call.function.name,
                summary="临时只读查询",
                arguments=_preview(call.function.arguments, TOOL_ARGUMENT_PREVIEW),
            ),
        )
        try:
            arguments = _decode_arguments(call.function.arguments)
            sql = arguments.get("sql")
            if not isinstance(sql, str):
                raise adhoc.AdhocError("invalid_sql", "sql 需要是文本。")
            self.adhoc.binding_for(context)
            body = adhoc.validate_sql(sql)
            try:
                controlled.budget.admit_tool()
            except BudgetExhausted as exc:
                raise RunAbort(self._budget_result(controlled, exc)) from exc
            result = await control.perform(
                lambda: self.adhoc.query(context, body), timeout=self.execution_timeout
            )
            observation = _sql_observation(result)
            status = "ok" if result.rows else "empty"
            summary = f"返回 {result.row_count} 行"
            code = None
        except ExecutionTimeout as exc:
            raise RunAbort(
                controlled.failure(
                    "execution_timeout",
                    message_for("execution_timeout"),
                    stop_reason="execution_timeout",
                )
            ) from exc
        except adhoc.AdhocError as exc:
            observation = _error_observation(call.function.name, exc.code, exc.message)
            status = "error"
            summary = exc.message
            code = exc.code
        except retail.RetailToolError as exc:
            observation = _error_observation(call.function.name, exc.code, exc.message)
            status = "error"
            summary = exc.message
            code = exc.code
        state.record_tool_result(step, call, ToolResult(call.id, status, observation, code))
        controlled.note_result(call.id, call.function.name, status)
        await _safe_emit(
            emit,
            RunToolFinished(
                step_id=step.id,
                tool_call_id=call.id,
                status=status,
                summary=summary,
                error_code=code,
                preview=_preview(observation, TOOL_RESULT_PREVIEW),
            ),
        )
        _record_ad_hoc(controlled, call, status, code)

    # -- 终态 -------------------------------------------------------------

    def _stop_result(
        self, controlled: ControlledRun, decision: StopDecision, state: AgentState
    ) -> Any:
        if decision.reason == "manual_review":
            return controlled.handoff(decision.message, partial_answer=state.last_answer)
        return controlled.failure(decision.reason, decision.message, stop_reason=decision.reason)

    @staticmethod
    def _budget_result(controlled: ControlledRun, exc: BudgetExhausted) -> RunFailed:
        return controlled.failure(exc.code, exc.message, stop_reason=exc.code)

    @staticmethod
    def _generate(state: AgentState, tools: list[Any], stream: bool) -> GenerateInput:
        return context_module.generate_input(
            messages=state.messages,
            continuation_token=state.continuation_token,
            tools=tools,
            stream=stream,
        )

    async def _emit_tool(
        self,
        emit: Emit,
        step: Step,
        call: ToolCall,
        status: Literal["ok", "empty", "error"],
        summary: str,
        *,
        code: str | None = None,
        preview: str = "",
    ) -> None:
        await _safe_emit(
            emit,
            RunToolFinished(
                step_id=step.id,
                tool_call_id=call.id,
                status=status,
                summary=summary[:400],
                error_code=code,
                preview=_preview(preview, TOOL_RESULT_PREVIEW),
            ),
        )


EXECUTION_FAILURES = frozenset(
    {"query_failed", "result_limit", "identity_rejected", "tool_unavailable"}
)


def _record_ad_hoc(
    controlled: ControlledRun,
    call: ToolCall,
    status: Literal["ok", "empty", "error"],
    code: str | None,
) -> None:
    """只有真正的执行失败计入连续失败；参数/权限前置拒绝交给无进展规则。"""

    if status != "error" or code in EXECUTION_FAILURES:
        decision = controlled.stop.record_call(
            call.function.name,
            call.function.arguments,
            ok=status != "error",
            reason=code or f"{call.function.name} 执行失败",
        )
        if decision is not None:
            controlled.pending_stop = decision


def _decode_arguments(raw: str) -> dict:
    import json

    try:
        value = json.loads(raw or "{}")
    except ValueError as exc:
        raise retail.RetailToolError("invalid_arguments", "工具参数不是有效 JSON。") from exc
    if not isinstance(value, dict):
        raise retail.RetailToolError("invalid_arguments", "工具参数必须是对象。")
    return value


def _tool_summary(name: str, observation: Observation) -> str:
    if observation.status == "ok":
        return "计划已更新" if name == TODO_TOOL else "关键结论已通过核验"
    return observation.error_code or "受控动作未通过"


def _summary(params: retail.RetailParams) -> str:
    label = "渠道汇总" if params.dimension == "channel" else f"商品拆分 {params.channel_code}"
    text = f"{label} {params.period.start.isoformat()} 至 {params.period.end.isoformat()}"
    if params.compare is not None:
        text += f"，对比 {params.compare.start.isoformat()} 至 {params.compare.end.isoformat()}"
    return text


def _file(run_id: UUID, state: AgentState) -> AnalysisFile:
    if state.export is None:
        return AnalysisFileNone()
    try:
        return artifact.build_file(run_id, state.export.result)
    except Exception:
        return AnalysisFileUnavailable(reason="export_failed")


def _products(state: AgentState) -> list[ProductRow]:
    if state.export is None or state.export.result.status != "ok":
        return []
    result = state.export.result
    if result.dimension != "product" or not result.channel_code:
        return []
    return [
        ProductRow(
            spu_code=row.code[:40] or "UNKNOWN",
            name=row.name[:120] or "未命名商品",
            channel_code=result.channel_code,
            paid_cent=row.paid_cent,
            compare_paid_cent=row.compare_paid_cent,
            delta_cent=row.delta_cent,
        )
        for row in result.rows[:50]
    ]


def _preview(text: str, limit: int) -> str:
    return (text or "")[:limit]


def _error_observation(tool: str, code: str, message: str) -> str:
    import json

    return json.dumps(
        {"tool": tool, "status": "error", "errorCode": code, "message": message[:400]},
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _catalog_observation(catalog: Any) -> str:
    import json

    payload = {
        "tool": context_module.CATALOG_TOOL_NAME,
        "status": "ok",
        "schema": catalog.schema_name,
        "release": catalog.release,
        "tables": [
            {
                "name": table.name,
                "columns": [
                    {"name": column.name, "type": column.data_type} for column in table.columns
                ],
            }
            for table in catalog.tables
        ],
        "truncated": catalog.truncated,
    }
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    while len(text.encode("utf-8")) > 4096 and payload["tables"]:
        payload["tables"] = payload["tables"][:-1]
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return text


def _sql_observation(result: Any) -> str:
    import json

    payload = {
        "tool": context_module.SQL_TOOL_NAME,
        "status": "ok",
        "columns": [{"name": column.name, "type": column.data_type} for column in result.columns],
        "rows": result.rows,
        "rowCount": result.row_count,
        "truncated": result.truncated,
    }
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    while len(text.encode("utf-8")) > 4096 and payload["rows"]:
        payload["rows"] = payload["rows"][:-1]
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return text


async def _safe_emit(emit: Emit, event: RunPacketEvent) -> None:
    try:
        await emit(event)
    except Exception:
        return


def build_executor(
    models: Any,
    retail_service: retail.RetailService,
    *,
    workflows: HybridWorkflows | None = None,
) -> AgentExecutor:
    """生产装配：代码内定义 + 既有模型服务 + 路由服务 + Retail 服务。"""

    settings = get_settings()
    handoff = frozenset(
        item.strip() for item in settings.compass_autonomy_handoff_on.split(",") if item.strip()
    )
    limits = BudgetLimits(
        max_tool_calls=settings.compass_autonomy_max_tool_calls,
        max_tokens=settings.compass_autonomy_token_budget,
        max_cost_micros=settings.compass_autonomy_cost_budget_micros,
        micros_per_1k_tokens=settings.compass_autonomy_micros_per_1k_tokens,
    )
    return AgentExecutor(
        definition=context_module.AgentDefinition(),
        models=models,
        routing=RoutingService(models, settings),
        retail_service=retail_service,
        adhoc_service=adhoc.AdhocQueryService(
            retail_service,
            max_rows=settings.compass_adhoc_max_rows,
            max_bytes=settings.compass_adhoc_max_bytes,
        ),
        budget_limits=limits,
        tenant_limits=settings.compass_tenant_run_limits,
        stop_config=StopConfig(handoff_on=handoff),
        execution_timeout=settings.compass_autonomy_execution_timeout_s,
        workflows=workflows,
    )


__all__ = [
    "AgentExecutor",
    "AgentState",
    "RunAbort",
    "RunCommand",
    "Step",
    "ToolResult",
    "build_executor",
    "message_for",
]
