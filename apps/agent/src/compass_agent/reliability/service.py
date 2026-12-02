"""Reliability showcase: 11 fixed scenarios over the production execution path.

One demo runs per Agent process. Each run owns an isolated ExecutionGate so a
quarantined slot only affects that classroom demonstration. Calls reuse the real
LiteLLM adapter, output validation, Runtime and ReliableExecutor, with an
in-process simulated provider instead of a vendor endpoint. Nothing here writes a
model_call row or reads a real Provider credential.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from typing import Any
from uuid import UUID, uuid5

from pydantic import SecretStr

from compass_agent.llm.admission import ExecutionGate
from compass_agent.llm.contracts import (
    ContinuationBinding,
    ExecutionRequest,
    InvocationContext,
    ModelSpec,
    ProviderAccess,
    RuntimeCancelled,
)
from compass_agent.llm.executor import ExecutionOutcome, ReliableExecutor
from compass_agent.llm.litellm_chat import LiteLLMChatAdapter
from compass_agent.llm.policy import CallPolicy, LogicalPolicy
from compass_agent.llm.runtime import Runtime
from compass_agent.models.errors import ModelError
from compass_agent.schemas import (
    ChatMessage,
    GenerateInput,
    ModelUsage,
    PlatformScope,
    ReliabilityCatalog,
    ReliabilityProgressEvent,
    ReliabilityRunRequest,
    ReliabilityScenario,
    ShowcaseAttempt,
    ShowcaseCall,
    ShowcaseCapacity,
    ShowcaseReport,
)

from .provider import SCENARIOS, SIMULATED_MODEL, SimulatedChat

MAX_CALLS = 20
MAX_SECONDS = 20
DEMO_CAPACITY = 2
DEMO_MAX_INFLIGHT = 4
# One simulated call may not consume the whole classroom demonstration budget.
CALL_SECONDS = 8.0
OVERLOAD_CAPACITY = 2
OVERLOAD_MAX_INFLIGHT = 5
OVERLOAD_CALLS = 12
# Two calls exhaust both isolated slots; the demo never waits on a dead deadline.
CLEANUP_CALLS = 2
DEMO_ACTOR = UUID("10000000-0000-4000-8000-0000000000aa")

SCENARIO_LABELS: dict[str, tuple[str, str, str]] = {
    "normal": (
        "正常完成",
        "一次尝试返回完整文本，片段成为可提交结果。",
        "1 条主生成调用，1 次尝试，状态 completed。",
    ),
    "recover_429": (
        "429 后恢复",
        "首次无正文 429 临时拒绝，退避后同快照重试成功。",
        "2 次尝试，第 2 次成功，只提交第二份正文。",
    ),
    "recover_503": (
        "503 后恢复",
        "首次无正文 503 临时拒绝，退避后同快照重试成功。",
        "2 次尝试，第 2 次成功，页面只出现成功内容。",
    ),
    "attempts_exhausted": (
        "次数耗尽",
        "两次尝试都被 429 拒绝，主生成停止。",
        "最多 2 次尝试，状态 failed，不切供应商。",
    ),
    "auth_stop": (
        "401 停止",
        "认证错误不属于临时拒绝，立即结束且不重试。",
        "1 次尝试，停止原因 non_retryable。",
    ),
    "sent_timeout": (
        "已发送超时",
        "请求已出站但结果未知，终止并保留未知用量。",
        "1 次尝试后被终止，结果未知、用量为 null。",
    ),
    "stream_interrupted": (
        "输出途中断流",
        "已展示片段后连接中断，保留片段并标记未完成。",
        "状态 incomplete，不重试、不提交、不可续接。",
    ),
    "schema_reject": (
        "Schema 拦截",
        "结构化输出不符合声明的 Schema，拒绝提交。",
        "状态 failed/incomplete，无有效结构结果，不进入下游。",
    ),
    "cancel": (
        "取消",
        "流式预览中点击停止，取消当前任务链。",
        "状态 canceled，片段保留，可确认清理的槽归还。",
    ),
    "overload": (
        "并发过载",
        "隔离 Gate K=2/N=5，同时提交 12 条调用。",
        "活跃执行不超过 2，逻辑名额不超过 5，其余明确过载。",
    ),
    "cleanup_quarantine": (
        "清理失败隔离",
        "资源关闭无法确认，对应执行槽保留隔离。",
        "1 个隔离槽，后续可用容量下降且不超过上限。",
    ),
}

SCHEMA = {
    "type": "object",
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
    "additionalProperties": False,
}


@dataclass(slots=True)
class _ActiveRun:
    call_id: UUID
    scenario: str
    deadline: float
    stopping: bool = False
    children: set[asyncio.Task[Any]] = field(default_factory=set)
    observation: Any = None


class ReliabilityService:
    def __init__(self) -> None:
        self._active: _ActiveRun | None = None
        self._closed = False
        # Pay the one-off import/catalog cost outside the demonstration deadline.
        try:
            from compass_agent.llm import catalog as llm_catalog

            llm_catalog.records()
        except Exception:
            pass

    def catalog(self) -> ReliabilityCatalog:
        return ReliabilityCatalog(
            items=[
                ReliabilityScenario(
                    id=name,
                    title=SCENARIO_LABELS[name][0],
                    summary=SCENARIO_LABELS[name][1],
                    expectation=SCENARIO_LABELS[name][2],
                )
                for name in SCENARIOS
            ],
            capacity=DEMO_CAPACITY,
            max_inflight=DEMO_MAX_INFLIGHT,
            max_calls=MAX_CALLS,
            max_seconds=MAX_SECONDS,
            running=self._active is not None,
        )

    def stop(self, call_id: UUID) -> bool:
        active = self._active
        if active is None or active.call_id != call_id:
            return False
        active.stopping = True
        for child in list(active.children):
            child.cancel()
        return True

    async def shutdown(self) -> None:
        self._closed = True
        active = self._active
        if active is None:
            return
        active.stopping = True
        for child in list(active.children):
            child.cancel()

    def begin(self, request: ReliabilityRunRequest) -> _ActiveRun:
        """Claim the single demo slot before the HTTP stream starts."""

        if self._closed:
            raise ModelError("unavailable", "Agent 正在关闭，演示不可用。")
        if request.scenario not in SCENARIOS:
            raise ModelError("validation_failed", "未知的可靠性演示场景。")
        if self._active is not None:
            if monotonic() < self._active.deadline:
                raise ModelError("conflict", "已有可靠性演示正在运行。")
            # A run whose root never started cannot hold the single slot forever.
            self._active = None
        active = _ActiveRun(
            call_id=request.call_id,
            scenario=request.scenario,
            deadline=monotonic() + MAX_SECONDS,
        )
        self._active = active
        return active

    async def execute(
        self,
        active: _ActiveRun,
        emit: Callable[[ReliabilityProgressEvent], Awaitable[None]],
        observation: Any = None,
    ) -> ShowcaseReport:
        active.observation = observation
        try:
            return await self._execute(active, emit)
        finally:
            if self._active is active:
                self._active = None

    async def run(
        self,
        request: ReliabilityRunRequest,
        emit: Callable[[ReliabilityProgressEvent], Awaitable[None]],
    ) -> ShowcaseReport:
        return await self.execute(self.begin(request), emit)

    def failed_report(self, active: _ActiveRun, note: str) -> ShowcaseReport:
        return ShowcaseReport(
            call_id=active.call_id,
            scenario=active.scenario,
            status="failed",
            started_at=datetime.now(UTC),
            duration_ms=0,
            calls=[],
            capacity=ShowcaseCapacity(
                capacity=DEMO_CAPACITY,
                max_inflight=DEMO_MAX_INFLIGHT,
                peak_active=0,
                peak_inflight=0,
                quarantined=0,
                remaining=DEMO_CAPACITY,
            ),
            note=note,
        )

    # -- orchestration -----------------------------------------------------

    async def _execute(
        self,
        active: _ActiveRun,
        emit: Callable[[ReliabilityProgressEvent], Awaitable[None]],
    ) -> ShowcaseReport:
        overload = active.scenario == "overload"
        gate = ExecutionGate(
            OVERLOAD_CAPACITY if overload else DEMO_CAPACITY,
            OVERLOAD_MAX_INFLIGHT if overload else DEMO_MAX_INFLIGHT,
        )
        started_at = datetime.now(UTC)
        started = monotonic()
        previews: dict[int, str] = {}
        sequence = 0

        async def progress(
            kind: str,
            label: str,
            *,
            index: int,
            text: str = "",
            call: ShowcaseCall | None = None,
        ) -> None:
            nonlocal sequence
            sequence += 1
            if sequence > 200:
                return
            await emit(
                ReliabilityProgressEvent(
                    call_id=active.call_id,
                    sequence=sequence,
                    kind=kind,  # type: ignore[arg-type]
                    label=label,
                    text=text,
                    call=call,
                )
            )

        calls: list[ShowcaseCall] = []
        note = ""
        try:
            async with asyncio.timeout(MAX_SECONDS):
                if overload:
                    tasks = [
                        self._spawn(
                            active,
                            self._call(
                                active,
                                gate,
                                index=index,
                                label=f"并发调用 {index}",
                                scenario="overload",
                                previews=previews,
                                progress=progress,
                            ),
                        )
                        for index in range(1, OVERLOAD_CALLS + 1)
                    ]
                    calls = list(
                        await asyncio.gather(
                            *(
                                self._await_call(active, task, index, f"并发调用 {index}", previews)
                                for index, task in enumerate(tasks, start=1)
                            )
                        )
                    )
                    note = "隔离 Gate K=2 / N=5，12 条调用中超出逻辑名额的调用直接返回过载。"
                elif active.scenario == "cleanup_quarantine":
                    for index in range(1, CLEANUP_CALLS + 1):
                        task = self._spawn(
                            active,
                            self._call(
                                active,
                                gate,
                                index=index,
                                label=f"清理隔离 {index}",
                                scenario=active.scenario,
                                previews=previews,
                                progress=progress,
                            ),
                        )
                        calls.append(
                            await self._await_call(
                                active, task, index, f"清理隔离 {index}", previews
                            )
                        )
                    note = "首次关闭未确认后，执行槽保持隔离，后续调用只使用剩余容量。"
                else:
                    label = "主生成"
                    task = self._spawn(
                        active,
                        self._call(
                            active,
                            gate,
                            index=1,
                            label=label,
                            scenario=active.scenario,
                            previews=previews,
                            progress=progress,
                        ),
                    )
                    calls.append(await self._await_call(active, task, 1, label, previews))
        except TimeoutError:
            note = "演示达到 20 秒期限，剩余调用已结束。"
        finally:
            for child in list(active.children):
                child.cancel()
            if active.children:
                await asyncio.gather(*active.children, return_exceptions=True)

        snapshot = gate.snapshot()
        capacity = ShowcaseCapacity(
            capacity=snapshot.capacity,
            max_inflight=snapshot.max_inflight,
            peak_active=snapshot.peak_active,
            peak_inflight=snapshot.peak_inflight,
            quarantined=snapshot.quarantined,
            remaining=snapshot.available,
        )
        status = (
            "canceled"
            if active.stopping
            else "failed"
            if note.startswith("演示达到")
            else "completed"
        )
        return ShowcaseReport(
            call_id=active.call_id,
            scenario=active.scenario,
            status=status,
            started_at=started_at,
            duration_ms=max(0, int((monotonic() - started) * 1000)),
            calls=calls[:MAX_CALLS],
            capacity=capacity,
            submitted_answers=[call.preview for call in calls if call.submitted][:MAX_CALLS],
            note=note,
        )

    def _spawn(
        self, active: _ActiveRun, coro: Coroutine[Any, Any, ShowcaseCall]
    ) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        active.children.add(task)
        task.add_done_callback(active.children.discard)
        return task

    async def _await_call(
        self,
        active: _ActiveRun,
        task: asyncio.Task[Any],
        index: int,
        label: str,
        previews: dict[int, str],
    ) -> ShowcaseCall:
        try:
            return await task
        except RuntimeCancelled as exc:
            if not active.stopping:
                raise
            return self._cancelled_call(index, label, exc, previews)
        except asyncio.CancelledError:
            if not active.stopping:
                raise
            return ShowcaseCall(
                sequence=index,
                label=label,
                status="canceled",
                stop_reason="canceled",
                usage=ModelUsage(),
                preview=previews.get(index, ""),
            )

    def _cancelled_call(
        self,
        index: int,
        label: str,
        exc: RuntimeCancelled,
        previews: dict[int, str],
    ) -> ShowcaseCall:
        summary = exc.summary
        attempts = []
        if summary is not None:
            attempts = [
                ShowcaseAttempt(
                    number=attempt.number,
                    status=attempt.status,
                    error_code=attempt.error_code,
                    sent=attempt.sent,
                    cleanup_confirmed=attempt.cleanup_confirmed,
                    usage=attempt.usage,
                )
                for attempt in summary.attempts
            ]
        return ShowcaseCall(
            sequence=index,
            label=label,
            status="canceled",
            stop_reason="canceled",
            attempts=attempts,
            usage=exc.result.usage,
            preview=previews.get(index, ""),
        )

    async def _call(
        self,
        active: _ActiveRun,
        gate: ExecutionGate,
        *,
        index: int,
        label: str,
        scenario: str,
        previews: dict[int, str],
        progress: Callable[..., Awaitable[None]],
    ) -> ShowcaseCall:
        provider = SimulatedChat(scenario)
        adapter = LiteLLMChatAdapter(completion=provider.completion)  # type: ignore[arg-type]
        runtime = Runtime({"litellm_chat": adapter, "systemone_decision": adapter})  # type: ignore[arg-type]
        executor = ReliableExecutor(runtime, gate)
        request, logical_policy = self._request(active, index, scenario)
        logical = (
            active.observation.logical(
                stage="showcase",
                call_id=str(request.context.call_id),
                provider_id=str(request.access.spec.provider_id),
                purpose="showcase",
            )
            if active.observation is not None
            else None
        )
        if logical is not None:
            logical.bind_model(
                model=request.access.spec.api_model,
                config_version=request.access.spec.config_version,
                binding_version=request.access.spec.binding_version,
                streamed=True,
            )

        await progress("call_started", label, index=index)

        async def preview(event: Any) -> None:
            if event.type != "text_delta":
                return
            previews[index] = previews.get(index, "") + event.text
            await progress("preview", label, index=index, text=event.text)

        try:
            outcome = await executor.execute(request, logical_policy, preview, logical)
        except asyncio.CancelledError:
            if logical is not None:
                logical.finish(status="canceled")
            raise
        except Exception:
            if logical is not None:
                logical.finish(status="failed", error_code="internal_error")
            raise
        call = self._finished_call(index, label, outcome, previews)
        if logical is not None:
            logical.finish(
                status=outcome.result.status,
                error_code=outcome.result.error.code if outcome.result.error else None,
                summary=outcome.summary,
                recorded=True,
            )
        await progress("call_finished", label, index=index, call=call)
        return call

    def _request(
        self,
        active: _ActiveRun,
        index: int,
        scenario: str,
    ) -> tuple[ExecutionRequest, LogicalPolicy]:
        provider_id = uuid5(active.call_id, f"provider-{index}")
        call_id = uuid5(active.call_id, f"call-{index}")
        started = monotonic()
        deadline = min(active.deadline, started + CALL_SECONDS)
        attempt_timeout = 1.2 if scenario == "sent_timeout" else 4.0
        input_value = GenerateInput(
            messages=[
                ChatMessage(role="system", content="课堂可靠性演示"),
                ChatMessage(role="user", content="请给出本周经营摘要。"),
            ],
            stream=True,
            output_format="schema" if scenario == "schema_reject" else "text",
            output_schema=SCHEMA if scenario == "schema_reject" else None,
            max_tokens=512,
        )
        request = ExecutionRequest(
            context=InvocationContext(
                call_id=call_id,
                capability_mode="diagnostic",
                continuation_binding=ContinuationBinding(
                    actor=DEMO_ACTOR,
                    scope=PlatformScope(kind="platform"),
                    provider=provider_id,
                    binding_version=1,
                ),
            ),
            access=ProviderAccess(
                spec=ModelSpec(
                    provider_id=provider_id,
                    config_version=1,
                    binding_version=1,
                    vendor="simulated",
                    kind="llm",
                    adapter="litellm_chat",
                    api_model=SIMULATED_MODEL,
                    sdk_model=SIMULATED_MODEL,
                    api_base="",
                ),
                api_key=SecretStr("simulation-only"),
            ),
            input=input_value,
            policy=CallPolicy(started_monotonic=started, deadline_monotonic=deadline),
        )
        return request, LogicalPolicy(max_attempts=2, attempt_timeout_s=attempt_timeout)

    @staticmethod
    def _finished_call(
        index: int,
        label: str,
        outcome: ExecutionOutcome,
        previews: dict[int, str],
    ) -> ShowcaseCall:
        summary = outcome.summary
        return ShowcaseCall(
            sequence=index,
            label=label,
            status=outcome.result.status,
            stop_reason=summary.stop_reason,
            attempts=[
                ShowcaseAttempt(
                    number=attempt.number,
                    status=attempt.status,
                    error_code=attempt.error_code,
                    sent=attempt.sent,
                    cleanup_confirmed=attempt.cleanup_confirmed,
                    usage=attempt.usage,
                )
                for attempt in summary.attempts
            ],
            usage=outcome.result.usage,
            preview=previews.get(index, ""),
            submitted=(outcome.result.status == "completed" and summary.stop_reason == "completed"),
        )


__all__ = ["ReliabilityService", "MAX_CALLS", "MAX_SECONDS"]
