import asyncio
import time
from typing import Any
from uuid import uuid4

import pytest
from compass_agent.llm.admission import ExecutionGate, RuntimeOverloaded
from compass_agent.llm.contracts import (
    GenerationOutput,
    RuntimeFailure,
)
from compass_agent.llm.executor import ReliableExecutor
from compass_agent.llm.policy import LogicalPolicy
from compass_agent.llm.runtime import Runtime
from compass_agent.models.service import ModelService
from compass_agent.schemas import (
    ChatMessage,
    GenerateInput,
    ModelUsage,
    PlatformScope,
    ProviderCreate,
    TenantScope,
    TextDeltaEvent,
    TrustedContext,
)


class _BadCloser:
    async def aclose(self) -> None:
        raise TimeoutError("simulated close timeout")


class ScriptedAdapter:
    def __init__(self, steps: list[dict[str, Any]]) -> None:
        self.steps = steps
        self.calls = 0

    async def invoke(self, request, session):
        self.calls += 1
        step = self.steps[min(self.calls - 1, len(self.steps) - 1)]
        delay = step.get("delay")
        if delay:
            await asyncio.sleep(delay)
        if step.get("not_sent"):
            session.resources.mark_not_sent()
        else:
            session.resources.mark_sent()
        status = step.get("status")
        if isinstance(status, int):
            session.resources.record_status(status)
        if step.get("partial"):
            await session.publish(TextDeltaEvent(call_id=request.context.call_id, text="片段"))
            session.progress.output = GenerationOutput(text="片段")
        if step.get("close_fails"):
            session.resources.register(_BadCloser())
        usage = step.get("usage", (2, 3, 0))
        session.progress.usage = ModelUsage(
            input_tokens=usage[0], output_tokens=usage[1], reasoning_tokens=usage[2]
        )
        if step.get("code"):
            raise RuntimeFailure(step["code"])
        session.progress.finish_reason = "stop"
        session.progress.normal_eof = True
        text = step.get("text", "ok")
        session.progress.output = GenerationOutput(text=text)
        return GenerationOutput(text=text)


def executor_for(adapter: ScriptedAdapter, gate: ExecutionGate | None = None) -> ReliableExecutor:
    runtime = Runtime({"litellm_chat": adapter, "systemone_decision": adapter})
    return ReliableExecutor(runtime, gate or ExecutionGate(2, 4))


def run_executor(executor: ReliableExecutor, request, policy: LogicalPolicy):
    return asyncio.run(executor.execute(request, policy))


def test_body_free_429_recovers_with_two_attempts(request_factory) -> None:
    adapter = ScriptedAdapter(
        [
            {"status": 429, "code": "model_rate_limited", "usage": (None, None, None)},
            {"text": "第二次成功", "usage": (5, 7, 0)},
        ]
    )
    executor = executor_for(adapter)
    outcome = run_executor(executor, request_factory(budget=10), LogicalPolicy(2, 30))

    assert adapter.calls == 2
    assert outcome.result.status == "completed"
    assert outcome.result.output.text == "第二次成功"  # type: ignore[union-attr]
    assert outcome.summary.stop_reason == "completed"
    assert outcome.summary.max_attempts == 2
    assert [attempt.status for attempt in outcome.summary.attempts] == ["failed", "completed"]
    assert [attempt.number for attempt in outcome.summary.attempts] == [1, 2]
    # The first attempt was sent without usage, so the aggregate stays unknown.
    assert outcome.result.usage.input_tokens is None
    assert outcome.result.usage.output_tokens is None


def test_usage_sums_when_every_attempt_reports_it(request_factory) -> None:
    adapter = ScriptedAdapter(
        [
            {"status": 429, "code": "model_rate_limited", "usage": (1, 2, 3)},
            {"text": "ok", "usage": (4, 5, 6)},
        ]
    )
    executor = executor_for(adapter)
    outcome = run_executor(executor, request_factory(budget=10), LogicalPolicy(2, 30))
    assert outcome.result.usage.input_tokens == 5
    assert outcome.result.usage.output_tokens == 7
    assert outcome.result.usage.reasoning_tokens == 9


def test_401_is_not_retried(request_factory) -> None:
    adapter = ScriptedAdapter([{"status": 401, "code": "model_authentication_failed"}])
    executor = executor_for(adapter)
    outcome = run_executor(executor, request_factory(budget=10), LogicalPolicy(2, 30))
    assert adapter.calls == 1
    assert outcome.result.status == "failed"
    assert outcome.summary.stop_reason == "non_retryable"
    assert len(outcome.summary.attempts) == 1


def test_confirmed_unsent_connection_failure_is_retried(request_factory) -> None:
    adapter = ScriptedAdapter(
        [
            {"not_sent": True, "code": "model_unavailable_upstream"},
            {"text": "ok"},
        ]
    )
    executor = executor_for(adapter)
    outcome = run_executor(executor, request_factory(budget=10), LogicalPolicy(2, 30))
    assert adapter.calls == 2
    assert outcome.result.status == "completed"


def test_exposed_fragment_blocks_retry_and_keeps_preview(request_factory) -> None:
    adapter = ScriptedAdapter(
        [
            {"status": 429, "code": "model_rate_limited", "partial": True},
            {"text": "不应出现"},
        ]
    )
    executor = executor_for(adapter)
    outcome = run_executor(executor, request_factory(budget=10), LogicalPolicy(2, 30))
    assert adapter.calls == 1
    assert outcome.result.status == "incomplete"
    assert outcome.summary.stop_reason == "non_retryable"
    assert outcome.result.output.text == "片段"  # type: ignore[union-attr]


def test_backoff_that_cannot_fit_the_deadline_ends_without_a_second_attempt(
    request_factory,
) -> None:
    adapter = ScriptedAdapter([{"status": 429, "code": "model_rate_limited"}])
    runtime = Runtime({"litellm_chat": adapter, "systemone_decision": adapter})
    executor = ReliableExecutor(
        runtime,
        ExecutionGate(2, 4),
        jitter=lambda low, high: 0.4,
    )
    outcome = run_executor(executor, request_factory(budget=0.2), LogicalPolicy(2, 30))
    assert adapter.calls == 1
    assert outcome.summary.stop_reason == "deadline_exceeded"
    assert outcome.result.error is not None
    assert outcome.result.error.code == "model_timeout"
    assert len(outcome.summary.attempts) == 1


def test_two_rejections_exhaust_attempts(request_factory) -> None:
    adapter = ScriptedAdapter([{"status": 503, "code": "model_unavailable_upstream"}])
    executor = executor_for(adapter)
    outcome = run_executor(executor, request_factory(budget=10), LogicalPolicy(2, 30))
    assert adapter.calls == 2
    assert outcome.result.status == "failed"
    assert outcome.summary.stop_reason == "attempts_exhausted"


def test_cleanup_failure_quarantines_slot(request_factory) -> None:
    adapter = ScriptedAdapter([{"text": "ok", "close_fails": True}])
    gate = ExecutionGate(1, 2)
    executor = executor_for(adapter, gate)
    outcome = run_executor(executor, request_factory(budget=10), LogicalPolicy(1, 30))
    assert outcome.result.cleanup_confirmed is False
    assert outcome.summary.stop_reason == "cleanup_unconfirmed"
    assert outcome.result.status == "failed"
    snapshot = gate.snapshot()
    assert snapshot.quarantined == 1
    assert snapshot.active == 1
    assert snapshot.available == 0


def test_deadline_while_waiting_for_slot_never_dispatches(request_factory) -> None:
    adapter = ScriptedAdapter([{"text": "ok"}])
    gate = ExecutionGate(1, 2)
    executor = executor_for(adapter, gate)

    async def scenario():
        await gate.acquire_slot()
        started = time.monotonic()
        request = request_factory(budget=0.2)
        assert request.policy.started_monotonic > 0
        outcome = await executor.execute(request, LogicalPolicy(1, 30))
        gate.finish_attempt(cleanup_confirmed=True)
        return outcome, time.monotonic() - started

    outcome, elapsed = asyncio.run(scenario())
    assert adapter.calls == 0
    assert outcome.summary.stop_reason == "deadline_exceeded"
    assert outcome.result.error is not None
    assert outcome.result.error.code == "model_timeout"
    assert outcome.result.usage.input_tokens is None
    assert elapsed < 2


def test_gate_rejects_third_logical_call(request_factory) -> None:
    gate = ExecutionGate(1, 2)
    gate.enter()
    gate.enter()
    with pytest.raises(RuntimeOverloaded):
        gate.enter()
    gate.leave()
    gate.leave()


def test_service_persists_attempt_summary_and_returns_it(engine) -> None:
    adapter = ScriptedAdapter(
        [
            {"status": 429, "code": "model_rate_limited", "usage": (None, None, None)},
            {"text": "成功", "usage": (6, 8, 0)},
        ]
    )
    service = ModelService(
        engine, Runtime({"litellm_chat": adapter, "systemone_decision": adapter})
    )
    platform = TrustedContext(
        actor_user_id=uuid4(), scope=PlatformScope(kind="platform"), purpose="manage"
    )
    tenant = TrustedContext(
        actor_user_id=uuid4(),
        scope=TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4()),
        purpose="chat",
    )

    async def scenario():
        saved = await service.create_provider(
            ProviderCreate(
                operation_id=uuid4(),
                catalog_id="deepseek/deepseek-v4-pro",
                api_model="deepseek-v4-pro",
                alias="可靠执行",
                base_url="https://api.deepseek.com",
                api_key="sk-test-key",
                enabled=True,
                chat_visible=True,
            ),
            platform,
        )
        call_id = uuid4()
        prepared = await service.prepare(
            call_id,
            saved.provider_id,
            GenerateInput(messages=[ChatMessage(role="user", content="本月表现如何")]),
            tenant,
        )
        response = await service.run(prepared, logical_policy=LogicalPolicy(2, 180))
        record = await service.call_record(call_id, tenant)
        return response, record

    response, record = asyncio.run(scenario())
    assert adapter.calls == 2
    assert response.status == "completed"
    assert response.execution is not None
    assert record.execution is not None
    assert record.execution.max_attempts == 2
    assert [attempt.number for attempt in record.execution.attempts] == [1, 2]
    assert record.execution.attempts[0].error_code == "model_rate_limited"
    assert record.execution.attempts[1].status == "completed"
    assert record.usage.input_tokens is None
    assert response.execution == record.execution


def test_root_registry_rejects_and_cancels(engine) -> None:
    from compass_agent.models.lifecycle import RootTaskRegistry, ServiceClosing

    async def scenario():
        registry = RootTaskRegistry()
        started = asyncio.Event()

        async def work():
            started.set()
            await asyncio.sleep(30)

        task = registry.start(work())
        await started.wait()
        registry._closing = True
        rejected = work()
        with pytest.raises(ServiceClosing):
            registry.start(rejected)
        rejected.close()
        closed = await registry.close(timeout=1)
        return closed, task.cancelled()

    closed, cancelled = asyncio.run(scenario())
    assert closed == 1
    assert cancelled is True


def test_cancelled_wait_does_not_release_someone_elses_slot(request_factory) -> None:
    adapter = ScriptedAdapter([{"text": "ok", "delay": 0.5}])
    gate = ExecutionGate(1, 2)
    executor = executor_for(adapter, gate)

    async def scenario():
        first = asyncio.create_task(
            executor.execute(request_factory(budget=5), LogicalPolicy(1, 30))
        )
        await asyncio.sleep(0.05)
        second = asyncio.create_task(
            executor.execute(request_factory(budget=5), LogicalPolicy(1, 30))
        )
        await asyncio.sleep(0.05)
        second.cancel()
        with pytest.raises(asyncio.CancelledError):
            await second
        assert gate.snapshot().active == 1
        result = await first
        return result

    outcome = asyncio.run(scenario())
    assert outcome.result.status == "completed"
    assert gate.snapshot().active == 0
    assert gate.snapshot().inflight == 0
