"""顺序 ReAct 执行器：复用既有模型层，固定只挂一个 Retail 查询工具。

一个 Run 内最多推进 6 个 Step；每个 Step 一次逻辑模型调用，模型返回的一批
ToolCall 顺序执行并把结果按原调用 ID 回填，然后进入下一轮，直到得到最终回答
或进入明确的失败/终止终态。这里不负责 Run 状态裁决，只通过 `RunControl` 提交。
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

from compass_agent.llm import capabilities as capability_rules
from compass_agent.llm.policy import LogicalPolicy
from compass_agent.models.errors import ModelError
from compass_agent.routing.service import RoutingService, SelectedRoute
from compass_agent.schemas import (
    AnalysisFile,
    AnalysisFileNone,
    AnalysisFileUnavailable,
    ChatMessage,
    GenerateInput,
    MainModelSelection,
    RunCompleted,
    RunFailed,
    RunPacketEvent,
    RunStepStarted,
    RunToolFinished,
    RunToolStarted,
    ToolCall,
    TrustedContext,
)
from compass_agent.settings import get_settings

from . import artifact, retail
from . import context as context_module
from .control import RunControl, RunStopped

# 单次 Run 的硬上限；与页面的 180 秒总期限共同防止失控循环。
MAX_STEPS = 6
MAX_REPLY_CHARS = 32_768

ERROR_LABELS = {
    "context_limit": "当前对话超出上下文上限，请新建对话后重试。",
    "step_limit": "本次分析超过最大轮次，已停止。",
    "run_timeout": "本次分析已超过执行期限。",
    "model_timeout": "模型调用超时，本次分析未完成。",
    "tool_unavailable": "零售数据查询当前不可用。",
    "internal_error": "本次分析未能完成，请稍后重试。",
    "record_write_failed": "调用结果可能已产生，请按调用 ID 核对。",
    "response_too_large": "本次回答超过长度上限，未提交结果。",
    "empty_output": "模型没有返回有效回答。",
    "provider_protocol_error": "模型没有按协议返回工具调用，请更换支持工具调用的模型。",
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
    """当前 Run 私有的模型消息、Step、续接 token 与导出候选。

    只由 Run 主协程写入；`continuation_token` 来自上一轮工具批次，用于跨轮
    续接供应商私有状态；`export` 始终指向最近一次成功且非空的商品查询。
    """

    messages: list[ChatMessage]
    steps: list[Step] = field(default_factory=list)
    continuation_token: str | None = None
    export: artifact.ExportCandidate | None = None

    def start_step(self) -> Step:
        step = Step(index=len(self.steps) + 1)
        self.steps.append(step)
        return step

    def record_tool_result(self, step: Step, call: ToolCall, result: ToolResult) -> None:
        step.tool_results.append(result)
        self.messages.append(
            ChatMessage(role="tool", tool_call_id=result.tool_call_id, content=result.observation)
        )


class AgentExecutor:
    """按请求装配的执行器；外部模型、Retail 查询均可注入以便受控测试。"""

    def __init__(
        self,
        *,
        definition: context_module.AgentDefinition,
        models: Any,
        routing: RoutingService,
        retail_service: retail.RetailService,
        max_steps: int = MAX_STEPS,
        route_selector: Callable[..., Awaitable[SelectedRoute]] | None = None,
        retail_query: Callable[..., Awaitable[retail.RetailQueryResult]] | None = None,
    ) -> None:
        self.definition = definition
        self.models = models
        self.routing = routing
        self.retail = retail_service
        self.max_steps = max_steps
        self._select = route_selector or routing.select_route
        self._query_retail = retail_query or retail_service.query

    async def run(
        self,
        command: RunCommand,
        context: TrustedContext,
        control: RunControl,
        emit: Emit,
        observation: Any | None = None,
    ) -> Any:
        """执行一个 Run，并保证任何异常路径都收口为唯一终态。"""

        try:
            return await self._run(command, context, control, emit, observation)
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
    ) -> Any:
        # 首轮组装代码内系统提示词、最多 12 个已完成问答对和当前问题。
        # 先做总字节检查，避免超限输入进入模型层后才失败。
        initial = context_module.initial_messages(
            self.definition,
            question=command.question,
            history=list(command.history),
            off_topic=False,
        )
        if context_module.context_bytes(initial) > context_module.MAX_INPUT_BYTES:
            return control.commit(
                RunFailed(error_code="context_limit", message=message_for("context_limit"))
            )
        selection_input = GenerateInput(messages=initial)
        # 分类与选模也占用同一个 Run 期限；停止请求同样会取消这次调用。
        try:
            selected = await control.perform(
                lambda: self._select(
                    call_id=command.request_id,
                    input_value=selection_input,
                    selection=command.selection,
                    context=context,
                    observation=observation,
                )
            )
        except RunStopped:
            raise
        except ModelError as exc:
            return control.commit(RunFailed(error_code=exc.code, message=exc.message))

        # 只有“可信范围匹配绑定 + 非闲聊 + 模型工具能力已验证”三者同时成立
        # 才挂工具；否则保留零工具回答路径，保证 Chat 在未配置 Retail 时可用。
        binding = self.retail.binding_for(context)
        capabilities = capability_rules.resolve(self.models.spec_for(selected.state))
        tools_enabled = (
            binding is not None
            and not selected.off_topic
            and capabilities.tools.state == "supported"
        )
        # Run 不向浏览器转发 token；stream 仅决定模型层内部读取方式。
        stream = capabilities.stream.state == "supported"
        # 工具是否挂载会改变系统提示词：未绑定 Retail 时明确告知模型不能查询，
        # 避免它输出伪工具调用文本并被当作最终回答。
        initial = context_module.initial_messages(
            self.definition,
            question=command.question,
            history=list(command.history),
            off_topic=selected.off_topic,
            tools_available=tools_enabled,
        )
        state = AgentState(messages=initial)
        tool = self.definition.tool_definition()

        for _ in range(self.max_steps):
            # 每轮模型调用前都做一次停止/期限检查，避免在停止后继续派发。
            control.ensure()
            step = state.start_step()
            await _safe_emit(emit, RunStepStarted(step_id=step.id, index=step.index))
            try:
                generate = context_module.generate_input(
                    messages=state.messages,
                    continuation_token=state.continuation_token,
                    tools_enabled=tools_enabled,
                    tool=tool,
                    stream=stream,
                )
            except Exception:
                return control.commit(
                    RunFailed(error_code="context_limit", message=message_for("context_limit"))
                )
            # 主生成最多两次尝试；单次上限取既有 180 秒与 Run 剩余时间的较小值。
            policy = LogicalPolicy(
                max_attempts=2, attempt_timeout_s=max(1.0, min(180.0, control.remaining_seconds()))
            )

            # 通过默认参数绑定当前循环变量，避免闭包捕获后续轮次的 step/generate。
            async def invoke(
                step_id: UUID = step.model_call_id,
                payload: GenerateInput = generate,
                logical: LogicalPolicy = policy,
            ) -> Any:
                prepared = await self.models.prepare(
                    step_id,
                    selected.state.id,
                    payload,
                    context,
                    deadline_at=datetime.now(UTC) + timedelta(seconds=control.remaining_seconds()),
                    logical_policy=logical,
                    observation=observation,
                    stage="inference",
                    capability_mode="agent_dispatch",
                )
                return await self.models.run(prepared, logical_policy=logical)

            try:
                response = await control.perform(invoke)
            except ModelError as exc:
                step.status = "failed"
                return control.commit(RunFailed(error_code=exc.code, message=exc.message))
            except RunStopped:
                step.status = "failed"
                raise

            if response.status != "completed":
                step.status = "failed"
                code = response.error_code or "model_failed"
                return control.commit(RunFailed(error_code=code, message=message_for(code)))

            # 只有正常协议终止且确实带工具调用才进入工具轮；其余情况走最终回答。
            calls = list(response.tool_calls)
            if response.finish_reason == "tool_calls" and calls:
                if len(calls) > 4:
                    step.status = "failed"
                    return control.commit(
                        RunFailed(
                            error_code="provider_protocol_error",
                            message=message_for("internal_error"),
                        )
                    )
                step.tool_calls = calls
                # 助手消息（文本 + 全部 tool_calls）必须整体保留，
                # 下一轮再做续接时前缀摘要才能与模型层封存的内容一致。
                state.messages.append(
                    ChatMessage(
                        role="assistant",
                        content=response.text or None,
                        tool_calls=calls,
                    )
                )
                # 同一批调用按模型给出的顺序执行；每条执行前再次检查停止。
                for call in calls:
                    control.ensure()
                    await _handle_tool(
                        call=call,
                        step=step,
                        state=state,
                        binding=binding,
                        tools_enabled=tools_enabled,
                        context=context,
                        control=control,
                        query=self._query_retail,
                        emit=emit,
                    )
                # 用本轮模型返回的私有 token 进入下一轮；观察消息已按原 ID 回填。
                state.continuation_token = response.continuation_token
                step.status = "completed"
                continue

            # 走到这里说明模型正常结束且没有结构化工具调用，正文是候选最终回答。
            answer = response.text.strip()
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
            step.status = "completed"
            file = _file(control.id, state)
            return control.commit(RunCompleted(final_answer=answer, file=file))

        # 达到最大轮次仍未得到最终回答，按明确失败收口，避免无限循环。
        return control.commit(RunFailed(error_code="step_limit", message=message_for("step_limit")))


async def _handle_tool(
    *,
    call: ToolCall,
    step: Step,
    state: AgentState,
    binding: retail.RetailBinding | None,
    tools_enabled: bool,
    context: TrustedContext,
    control: RunControl,
    query: Callable[..., Awaitable[retail.RetailQueryResult]],
    emit: Emit,
) -> None:
    """校验并执行一条 ToolCall；失败也按原调用 ID 写回可解释的观察结果。"""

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
        ),
    )
    # 名称/参数/绑定校验失败时不访问数据库，但仍向模型回填类型化错误。
    if prepared is None:
        assert error is not None
        observation = retail.error_observation(error.code)
        state.record_tool_result(step, call, ToolResult(call.id, "error", observation, error.code))
        await _safe_emit(
            emit,
            RunToolFinished(
                step_id=step.id,
                tool_call_id=call.id,
                status="error",
                summary=f"查询未执行（{error.code}）。",
                error_code=error.code,
            ),
        )
        return
    # 查询独占连接；取消时由 Retail 服务发送 cancel_safe 并回报清理状态。
    result = await control.perform(lambda: query(prepared, control))
    if not control.cleanup_confirmed:
        raise RunStopped("cleanup")
    observation = retail.observation_payload(result)
    state.record_tool_result(
        step,
        call,
        ToolResult(call.id, result.status, observation, result.error_code),
    )
    # 只有成功且非空的商品拆分才成为 CSV 候选；后一次成功覆盖前一次。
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
        ),
    )


def _summary(params: retail.RetailParams) -> str:
    label = "渠道汇总" if params.dimension == "channel" else f"商品拆分 {params.channel_code}"
    text = f"{label} {params.period.start.isoformat()} 至 {params.period.end.isoformat()}"
    if params.compare is not None:
        text += f"，对比 {params.compare.start.isoformat()} 至 {params.compare.end.isoformat()}"
    return text


def _file(run_id: UUID, state: AgentState) -> AnalysisFile:
    """把导出候选转换为终态文件；没有候选时明确返回 none。"""

    if state.export is None:
        return AnalysisFileNone()
    try:
        return artifact.build_file(run_id, state.export.result)
    except Exception:
        return AnalysisFileUnavailable(reason="export_failed")


async def _safe_emit(emit: Emit, event: RunPacketEvent) -> None:
    # 进度只是展示信息，发送失败不能影响 Run 的执行与终态。
    try:
        await emit(event)
    except Exception:
        return


def build_executor(models: Any, retail_service: retail.RetailService) -> AgentExecutor:
    """生产装配：代码内定义 + 既有模型服务 + 路由服务 + Retail 服务。"""

    settings = get_settings()
    return AgentExecutor(
        definition=context_module.AgentDefinition(),
        models=models,
        routing=RoutingService(models, settings),
        retail_service=retail_service,
    )


__all__ = [
    "AgentExecutor",
    "AgentState",
    "RunCommand",
    "Step",
    "ToolResult",
    "build_executor",
    "message_for",
]
