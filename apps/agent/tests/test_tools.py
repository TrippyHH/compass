import asyncio
import base64
import json
from uuid import uuid4

import pytest
from compass_agent.runtime.budget import AutonomyBudget, BudgetLimits
from compass_agent.schemas import (
    TenantScope,
    ToolCall,
    ToolCallFunction,
    ToolDefinition,
    ToolFunction,
    TrustedContext,
)
from compass_agent.tools.artifacts import ArtifactStore
from compass_agent.tools.contracts import (
    ApprovalRequired,
    ToolEffectUnconfirmed,
    ToolInvocation,
    ToolOutcome,
    ToolPolicy,
    ToolRejected,
    ToolSpec,
)
from compass_agent.tools.dispatcher import ToolDispatcher
from compass_agent.tools.registry import ToolRegistry
from compass_agent.tools.runtime import APPLY_BUDGET_DEFINITION, _read_artifact

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Zl1sAAAAASUVORK5CYII="
)


def context() -> TrustedContext:
    return TrustedContext(
        actor_user_id=uuid4(),
        scope=TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4()),
        purpose="chat",
    )


def invocation(store: ArtifactStore | None = None) -> ToolInvocation:
    return ToolInvocation(
        run_id=uuid4(),
        step_id=uuid4(),
        tool_call_id="call-1",
        context=context(),
        control=None,
        budget=AutonomyBudget(BudgetLimits(max_tool_calls=10)),
        artifacts=store or ArtifactStore(),
    )


def call(name: str, arguments: dict) -> ToolCall:
    return ToolCall(
        id="call-1", function=ToolCallFunction(name=name, arguments=json.dumps(arguments))
    )


def test_unknown_and_invalid_calls_never_reach_handler() -> None:
    calls = 0

    async def handler(arguments, inv):
        nonlocal calls
        calls += 1
        return ToolOutcome(status="ok", data={"ok": True})

    definition = ToolDefinition(
        function=ToolFunction(
            name="trusted",
            description="test",
            parameters={
                "type": "object",
                "properties": {"value": {"type": "string"}},
                "required": ["value"],
            },
        )
    )
    registry = ToolRegistry()
    registry.register(ToolSpec(definition, ToolPolicy("read_only", "none"), handler))
    registry.freeze()
    dispatcher = ToolDispatcher(registry)

    async def scenario():
        with pytest.raises(ToolRejected) as unknown:
            await dispatcher.dispatch(call("missing", {}), invocation())
        assert unknown.value.code == "unknown_tool"
        with pytest.raises(ToolRejected) as invalid:
            await dispatcher.dispatch(call("trusted", {}), invocation())
        assert invalid.value.code == "invalid_tool_arguments"
        assert calls == 0

    asyncio.run(scenario())


def test_approval_precedes_execution_and_batch_preflight_is_zero_dispatch() -> None:
    calls = 0
    dispatched = []

    async def handler(arguments, inv):
        nonlocal calls
        calls += 1
        dispatched.append((inv.tool_call_id, inv.action_id))
        if arguments.get("adjustmentCent") == -4000:
            raise TimeoutError("远端已记录调整，响应丢失")
        return ToolOutcome(status="ok")

    registry = ToolRegistry()
    registry.register(
        ToolSpec(APPLY_BUDGET_DEFINITION, ToolPolicy("external_write", "required"), handler)
    )
    registry.register(
        ToolSpec(
            ToolDefinition(
                function=ToolFunction(
                    name="safe", description="test", parameters={"type": "object", "properties": {}}
                )
            ),
            ToolPolicy("read_only", "none"),
            handler,
        )
    )
    registry.freeze()
    dispatcher = ToolDispatcher(registry)
    budget = AutonomyBudget(BudgetLimits(max_tool_calls=10))
    inv = ToolInvocation(
        run_id=uuid4(),
        step_id=uuid4(),
        tool_call_id="approval",
        context=context(),
        control=None,
        budget=budget,
        artifacts=ArtifactStore(),
    )

    async def scenario():
        original = call("apply_budget", {"adjustmentCent": -5000})
        with pytest.raises(ApprovalRequired) as first:
            await dispatcher.dispatch(original, inv)
        with pytest.raises(ApprovalRequired) as retry:
            await dispatcher.dispatch_batch([original], inv)
        assert retry.value.proposal.approval_id == first.value.proposal.approval_id
        changed = original.model_copy(
            update={
                "function": original.function.model_copy(
                    update={"arguments": '{"adjustmentCent":-4000}'}
                )
            }
        )
        with pytest.raises(ApprovalRequired) as revised:
            await dispatcher.dispatch(
                changed, inv, approved_action_id=first.value.proposal.approval_id
            )
        assert revised.value.proposal.approval_id != first.value.proposal.approval_id
        assert calls == 0
        assert budget.tool_calls_used == 0
        with pytest.raises(ApprovalRequired):
            await dispatcher.dispatch_batch(
                [call("safe", {}), call("apply_budget", {})], inv, mode="parallel"
            )
        assert calls == 0
        await dispatcher.dispatch(
            original, inv, approved_action_id=first.value.proposal.approval_id
        )
        assert calls == 1
        assert budget.tool_calls_used == 1
        with pytest.raises(ToolEffectUnconfirmed) as unknown:
            await dispatcher.dispatch(
                changed, inv, approved_action_id=revised.value.proposal.approval_id
            )
        assert unknown.value.action_id == revised.value.proposal.approval_id
        assert calls == 2
        assert dispatched == [
            (original.id, first.value.proposal.approval_id),
            (changed.id, revised.value.proposal.approval_id),
        ]
        assert inv.action_id is None

    asyncio.run(scenario())


def test_serial_and_parallel_preserve_call_order() -> None:
    active = 0
    maximum = 0

    async def handler(arguments, inv):
        nonlocal active, maximum
        active += 1
        maximum = max(maximum, active)
        await asyncio.sleep(0.02)
        active -= 1
        return ToolOutcome(status="ok", data={"value": arguments["value"]})

    def spec(value: str) -> ToolSpec:
        return ToolSpec(
            ToolDefinition(
                function=ToolFunction(
                    name=value,
                    description="test",
                    parameters={"type": "object", "properties": {"value": {"type": "string"}}},
                )
            ),
            ToolPolicy("read_only", "none"),
            handler,
        )

    registry = ToolRegistry()
    for name in ("a", "b", "c"):
        registry.register(spec(name))
    registry.freeze()
    dispatcher = ToolDispatcher(registry, max_concurrency=2)
    inv = invocation()

    async def scenario():
        serial = await dispatcher.dispatch_batch(
            [call("a", {"value": "a"}), call("b", {"value": "b"})], inv, mode="serial"
        )
        assert [getattr(item, "data", {})["value"] for item in serial.outcomes] == ["a", "b"]
        assert maximum == 1
        parallel = await dispatcher.dispatch_batch(
            [call("a", {"value": "a"}), call("b", {"value": "b"}), call("c", {"value": "c"})],
            inv,
            mode="parallel",
        )
        assert [getattr(item, "data", {})["value"] for item in parallel.outcomes] == ["a", "b", "c"]
        assert maximum <= 2

    asyncio.run(scenario())


def test_python_analysis_registers_png_and_artifact_can_be_read() -> None:
    encoded = base64.b64encode(PNG).decode()
    code = (
        "import base64\n"
        "from pathlib import Path\n"
        'data_values = data["values"]\n'
        'result = {"sum": sum(data_values), "delta": data_values[-1] - data_values[0]}\n'
        'Path("output").mkdir(exist_ok=True)\n'
        f'Path("output/chart.png").write_bytes(base64.b64decode("{encoded}"))\n'
    )

    async def scenario():
        from compass_agent.tools.runtime import build_tool_runtime

        _, dispatcher = build_tool_runtime()
        inv = invocation()
        outcome = await dispatcher.dispatch(
            call("python_analysis", {"code": code, "data": {"values": [10, 20, 35]}}), inv
        )
        assert outcome.status == "ok"
        assert outcome.data["result"]["sum"] == 65
        assert len(outcome.artifacts) == 1
        artifact = outcome.artifacts[0]
        assert artifact.media_type == "image/png"
        assert artifact.size == len(PNG)
        read = await _read_artifact({"artifactId": str(artifact.artifact_id)}, inv)
        assert read.data["artifact"]["sha256"] == artifact.sha256
        assert base64.b64decode(read.data["contentBase64"]) == PNG

    asyncio.run(scenario())


def test_python_analysis_timeout_is_rejected(monkeypatch) -> None:
    import compass_agent.tools.runtime as runtime

    async def scenario():
        monkeypatch.setattr(runtime, "ANALYSIS_TIMEOUT", 3.0)
        _, dispatcher = runtime.build_tool_runtime()
        with pytest.raises(ToolRejected) as timeout:
            await dispatcher.dispatch(
                call("python_analysis", {"code": "import time; time.sleep(8)", "data": {}}),
                invocation(),
            )
        assert timeout.value.code == "analysis_timeout"

    asyncio.run(scenario())


def test_python_analysis_error_is_classified() -> None:
    async def scenario():
        from compass_agent.tools.runtime import build_tool_runtime

        _, dispatcher = build_tool_runtime()
        outcome = await dispatcher.dispatch(
            call("python_analysis", {"code": "raise ValueError('boom')", "data": {}}), invocation()
        )
        assert outcome.status == "error"
        assert outcome.error_code == "analysis_failed"

    asyncio.run(scenario())


def test_python_analysis_works_on_windows_selector_loop() -> None:
    import os

    policy_type = getattr(asyncio, "WindowsSelectorEventLoopPolicy", None)
    if os.name != "nt" or policy_type is None:
        pytest.skip("Windows Selector loop only")

    async def scenario():
        from compass_agent.tools.runtime import build_tool_runtime

        _, dispatcher = build_tool_runtime()
        return await dispatcher.dispatch(
            call("python_analysis", {"code": 'result = {"sum": 3}', "data": {}}),
            invocation(),
        )

    old = asyncio.get_event_loop_policy()
    asyncio.set_event_loop_policy(policy_type())
    try:
        outcome = asyncio.run(scenario())
    finally:
        asyncio.set_event_loop_policy(old)
    assert outcome.status == "ok"
    assert outcome.data["result"] == {"sum": 3}
