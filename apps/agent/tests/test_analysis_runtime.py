import asyncio
import base64
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from compass_agent.llm.contracts import ModelSpec
from compass_agent.main import app
from compass_agent.routing.service import SelectedRoute
from compass_agent.runtime import artifact, retail
from compass_agent.runtime.context import AgentDefinition, initial_messages
from compass_agent.runtime.control import (
    OwnerKey,
    RunCapacityExceeded,
    RunControl,
    RunRegistry,
)
from compass_agent.runtime.executor import AgentExecutor, RunCommand
from compass_agent.schemas import (
    AnalysisFileNone,
    ChatMessage,
    GenerateInput,
    Intent,
    MainModelSelection,
    ModelRoute,
    PlatformScope,
    RoutingFeatures,
    RoutingMetrics,
    RunCompleted,
    RunFailed,
    RunStepStarted,
    RunToolFinished,
    RunToolStarted,
    TenantScope,
    ToolCall,
    ToolCallFunction,
    TrustedContext,
)
from fastapi.testclient import TestClient
from pydantic import SecretStr

PROVIDER_ID = uuid4()
DIGEST = "a" * 64


def context_for(*, tenant_id: UUID, workspace_id: UUID) -> TrustedContext:
    return TrustedContext(
        actor_user_id=uuid4(),
        scope=TenantScope(kind="tenant", tenant_id=tenant_id, workspace_id=workspace_id),
        purpose="chat",
    )


def owner_for(context: TrustedContext) -> OwnerKey:
    scope = context.scope
    assert isinstance(scope, TenantScope)
    return OwnerKey(
        actor_user_id=context.actor_user_id,
        tenant_id=scope.tenant_id,
        workspace_id=scope.workspace_id,
    )


def tool_call(call_id: str, arguments: dict, name: str = "retail_sales") -> ToolCall:
    return ToolCall(
        id=call_id,
        function=ToolCallFunction(name=name, arguments=json.dumps(arguments)),
    )


def response(**kwargs) -> SimpleNamespace:
    values = {
        "status": "completed",
        "text": "",
        "tool_calls": [],
        "finish_reason": "stop",
        "error_code": None,
        "continuation_token": None,
    }
    values.update(kwargs)
    return SimpleNamespace(**values)


class FakeModels:
    def __init__(self, script: list[SimpleNamespace]) -> None:
        self.script = script
        self.prepared: list[dict] = []
        self.inputs: list[GenerateInput] = []

    def spec_for(self, state) -> ModelSpec:
        return ModelSpec(
            provider_id=state.id,
            config_version=1,
            binding_version=1,
            vendor="deepseek",
            kind="llm",
            adapter="litellm_chat",
            api_model="deepseek-flash",
            sdk_model="deepseek/deepseek-flash",
            api_base="",
        )

    async def prepare(self, call_id, provider_id, value, context, **kwargs):
        self.inputs.append(value)
        self.prepared.append({"call_id": call_id, "value": value, **kwargs})
        return SimpleNamespace(call_id=call_id)

    async def run(self, prepared, **kwargs):
        return self.script.pop(0)


def selected(*, off_topic: bool = False) -> SelectedRoute:
    return SelectedRoute(
        state=cast(Any, SimpleNamespace(id=PROVIDER_ID)),
        intent=Intent(category_id="business_channel", scene_id="SC-02"),
        features=RoutingFeatures(
            task_type="metric_lookup", difficulty="L1", response_mode="answer"
        ),
        routing=ModelRoute(
            mode="fixed",
            provider_id=PROVIDER_ID,
            model="deepseek-flash",
            reason="user_fixed_main_model",
            dictionary_version="v1",
            routing_version="r1",
        ),
        prompt="system",
        off_topic=off_topic,
        generate_input=GenerateInput(messages=[ChatMessage(role="user", content="hi")]),
        deadline_at=datetime.now(UTC) + timedelta(seconds=170),
        metrics=RoutingMetrics(),
    )


def channel_result() -> retail.RetailQueryResult:
    days = retail.DateRange(start=retail.date(2025, 11, 17), end=retail.date(2025, 11, 24))
    compare = retail.DateRange(start=retail.date(2025, 11, 24), end=retail.date(2025, 12, 1))
    return retail.RetailQueryResult(
        status="ok",
        dimension="channel",
        period=days,
        compare=compare,
        channel_code=None,
        rows=(
            retail.RetailRow("POS", "门店", 1410889, 543596, -867293),
            retail.RetailRow("TMALL", "天猫", 900000, 880000, -20000),
        ),
        total_paid_cent=2310889,
        total_compare_paid_cent=1423596,
    )


def product_result() -> retail.RetailQueryResult:
    days = retail.DateRange(start=retail.date(2025, 11, 17), end=retail.date(2025, 11, 24))
    compare = retail.DateRange(start=retail.date(2025, 11, 24), end=retail.date(2025, 12, 1))
    return retail.RetailQueryResult(
        status="ok",
        dimension="product",
        period=days,
        compare=compare,
        channel_code="POS",
        rows=(
            retail.RetailRow("SPU3", "跑步鞋", 100000, 611199, 511199),
            retail.RetailRow("SPU1", "外套", 200000, 459344, 259344),
        ),
        total_paid_cent=300000,
        total_compare_paid_cent=1070543,
    )


class Harness:
    def __init__(self, script, *, results=None, binding: bool = True):
        self.tenant_id = uuid4()
        self.workspace_id = uuid4()
        self.context = context_for(tenant_id=self.tenant_id, workspace_id=self.workspace_id)
        self.control = RunControl(owner=owner_for(self.context))
        self.models = FakeModels(script)
        self.route_calls: list[dict] = []
        self.bindings = (
            retail.RetailBinding(
                tenant_id=self.tenant_id,
                workspace_id=self.workspace_id,
                retail_tenant_id=101,
                release="retail-dev-test",
                digest=DIGEST,
                role="retail_a_east",
                schema="core",
            )
            if binding
            else None
        )
        self.query_calls: list[retail.PreparedRetailCall] = []
        self.results = results or {}

        async def route_selector(**kwargs):
            self.route_calls.append(kwargs)
            return selected()

        async def query_result(prepared, control):
            self.query_calls.append(prepared)
            return self.results.get(prepared.params.dimension, channel_result())

        self.retail = retail.RetailService(
            retail.RetailConfig(
                binding=self.bindings,
                dsn="postgresql://readonly/test" if binding else None,
                error=None,
            )
        )
        self.executor = AgentExecutor(
            definition=AgentDefinition(),
            models=self.models,
            routing=cast(Any, SimpleNamespace()),
            retail_service=self.retail,
            route_selector=route_selector,
            retail_query=query_result,
        )
        self.events: list = []

    async def emit(self, event) -> None:
        self.events.append(event)

    def command(self, question: str = "比较两段渠道") -> RunCommand:
        return RunCommand(
            request_id=uuid4(),
            question=question,
            history=(),
            selection=MainModelSelection(mode="fixed", provider_id=PROVIDER_ID),
        )

    def run(self, question: str = "比较两段渠道"):
        return asyncio.run(
            self.executor.run(self.command(question), self.context, self.control, self.emit)
        )


def test_two_round_tool_run_completes_with_csv(monkeypatch) -> None:
    channel_args = {
        "dimension": "channel",
        "period": {"start": "2025-11-17", "end": "2025-11-24"},
        "compareTo": {"start": "2025-11-24", "end": "2025-12-01"},
    }
    product_args = {**channel_args, "dimension": "product", "channelCode": "POS"}
    script = [
        response(
            tool_calls=[tool_call("call-1", channel_args)],
            finish_reason="tool_calls",
            continuation_token="t1",
        ),
        response(
            tool_calls=[tool_call("call-2", product_args)],
            finish_reason="tool_calls",
            continuation_token="t2",
        ),
        response(text="服饰渠道贡献了本周大部分降幅。"),
    ]
    harness = Harness(script, results={"channel": channel_result(), "product": product_result()})
    result = harness.run()

    assert isinstance(result, RunCompleted)
    assert result.final_answer.startswith("服饰渠道")
    assert result.file.status == "ready"
    payload = base64.b64decode(result.file.content_base64)
    text = payload.decode("utf-8-sig")
    assert text.splitlines()[0] == (
        "channel_code,spu_code,spu_name,period_start,period_end,compare_start,compare_end,"
        "paid_cent,compare_paid_cent,delta_cent"
    )
    assert "POS,SPU3,跑步鞋" in text
    assert len(harness.models.prepared) == 3
    assert [item["capability_mode"] for item in harness.models.prepared] == ["agent_dispatch"] * 3
    # The second request carries the assistant tool call and the observation with the same id.
    second = harness.models.inputs[1]
    assert second.continuation_token == "t1"
    assert [message.role for message in second.messages] == ["system", "user", "assistant", "tool"]
    assert second.messages[2].tool_calls is not None
    assert second.messages[2].tool_calls[0].id == "call-1"
    assert second.messages[3].tool_call_id == "call-1"
    assert len(harness.query_calls) == 2
    names = [event.type for event in harness.events]
    assert names.count("step.started") == 3
    assert names.count("tool.started") == 2
    assert names.count("tool.finished") == 2


def test_same_batch_calls_are_executed_in_order_with_original_ids() -> None:
    first = {
        "dimension": "channel",
        "period": {"start": "2025-11-17", "end": "2025-11-24"},
    }
    second = {
        "dimension": "channel",
        "period": {"start": "2025-11-24", "end": "2025-12-01"},
    }
    script = [
        response(
            tool_calls=[tool_call("a", first), tool_call("b", second)],
            finish_reason="tool_calls",
            continuation_token="tok",
        ),
        response(text="已按两段分别查询。"),
    ]
    harness = Harness(script)
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert [call.tool_call_id for call in harness.query_calls] == ["a", "b"]
    third = harness.models.inputs[1]
    tool_messages = [message for message in third.messages if message.role == "tool"]
    assert [message.tool_call_id for message in tool_messages] == ["a", "b"]
    assert third.continuation_token == "tok"


def test_unknown_tool_and_invalid_arguments_never_reach_the_database() -> None:
    good_period = {"start": "2025-11-17", "end": "2025-11-24"}
    script = [
        response(
            tool_calls=[
                tool_call("unknown", {"dimension": "channel"}, name="drop_tables"),
                tool_call(
                    "bad-date",
                    {
                        "dimension": "channel",
                        "period": {"start": "2025-13-01", "end": "2025-12-01"},
                    },
                ),
                tool_call(
                    "bad-product",
                    {"dimension": "product", "period": good_period},
                ),
            ],
            finish_reason="tool_calls",
            continuation_token="tok",
        ),
        response(text="资料不足，已说明查询限制。"),
    ]
    harness = Harness(script)
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert harness.query_calls == []
    statuses = [event for event in harness.events if event.type == "tool.finished"]
    assert [(event.tool_call_id, event.status) for event in statuses] == [
        ("unknown", "error"),
        ("bad-date", "error"),
        ("bad-product", "error"),
    ]
    assert [event.error_code for event in statuses] == [
        "unknown_tool",
        "invalid_arguments",
        "invalid_channel_code",
    ]


def test_model_failure_ends_the_run_with_the_safe_code() -> None:
    harness = Harness([response(status="failed", error_code="model_timeout")])
    result = harness.run()
    assert isinstance(result, RunFailed)
    assert result.error_code == "model_timeout"
    assert harness.query_calls == []


def test_context_limit_stops_before_any_model_call() -> None:
    harness = Harness([])
    command = RunCommand(
        request_id=uuid4(),
        question="问题",
        history=tuple(("问" * 4000, "答" * 4000) for _ in range(12)),
        selection=MainModelSelection(mode="auto"),
    )
    result = asyncio.run(
        harness.executor.run(command, harness.context, harness.control, harness.emit)
    )
    assert isinstance(result, RunFailed)
    assert result.error_code == "context_limit"
    assert harness.models.prepared == []


def test_control_stop_wins_over_a_late_completion() -> None:
    control = RunControl(owner=OwnerKey(uuid4(), uuid4(), uuid4()))
    assert control.request_stop("user") is True
    late = RunCompleted(final_answer="late", file=AnalysisFileNone())
    terminal = control.commit(late)
    assert terminal.status == "canceled"
    assert control.commit(late) is terminal
    assert control.request_stop("user") is False


def test_control_cleanup_unconfirmed_is_reported() -> None:
    control = RunControl(owner=OwnerKey(uuid4(), uuid4(), uuid4()))
    control.request_stop("user")
    control.mark_cleanup(False)
    result = control.commit(RunCompleted(final_answer="x", file=AnalysisFileNone()))
    assert result.status == "cleanup_unconfirmed"


def test_executor_cancellation_returns_canceled() -> None:
    harness = Harness([])

    async def slow(**kwargs):
        await asyncio.sleep(5)
        return selected()

    async def scenario():
        harness.executor._select = slow  # type: ignore[assignment]
        task = asyncio.create_task(
            harness.executor.run(harness.command(), harness.context, harness.control, harness.emit)
        )
        await asyncio.sleep(0)
        harness.control.request_stop("user")
        return await task

    result = asyncio.run(scenario())
    assert result.status == "canceled"


def test_registry_owner_scope_capacity_and_terminal_summary() -> None:
    registry = RunRegistry(max_active=1)
    owner = OwnerKey(uuid4(), uuid4(), uuid4())
    control = registry.register(owner)
    with pytest.raises(RunCapacityExceeded):
        registry.register(owner)
    control.commit(RunFailed(error_code="internal_error", message="x"))
    registry.finish(control)
    summary = registry.summary(control.id)
    assert summary is not None and summary.status == "failed"
    assert summary.owner == owner
    assert registry.active_count == 0


@pytest.mark.parametrize(
    ("arguments", "code"),
    [
        (
            '{"dimension":"channel","period":{"start":"2025-11-17","end":"2025-11-24"},'
            '"period":{"start":"2025-11-18","end":"2025-11-24"}}',
            "invalid_arguments",
        ),
        (
            '{"dimension":"channel","period":{"start":"2025-11-24","end":"2025-11-17"}}',
            "invalid_period",
        ),
        (
            '{"dimension":"product","period":{"start":"2025-11-17","end":"2025-11-24"}}',
            "invalid_channel_code",
        ),
        (
            '{"dimension":"channel","period":{"start":"2025-11-17","end":"2025-11-24"},'
            '"channelCode":"POS"}',
            "invalid_channel_code",
        ),
        (
            '{"dimension":"channel","period":{"start":"2025-11-17","end":"2025-11-24"},'
            '"sql":"select 1"}',
            "invalid_arguments",
        ),
    ],
)
def test_retail_prepare_rejects_before_any_connection(arguments: str, code: str) -> None:
    binding = retail.RetailBinding(
        tenant_id=uuid4(),
        workspace_id=uuid4(),
        retail_tenant_id=101,
        release="r",
        digest=DIGEST,
        role="retail_a_east",
        schema="core",
    )
    call = ToolCall(id="c1", function=ToolCallFunction(name="retail_sales", arguments=arguments))
    with pytest.raises(retail.RetailToolError) as captured:
        retail.prepare_retail_call(call, binding)
    assert captured.value.code == code


def test_retail_config_is_empty_or_complete() -> None:
    from compass_agent.settings import Settings

    empty = Settings(compass_retail_run_scope="", compass_retail_run_readonly_dsn=SecretStr(""))
    assert retail.load_retail_config(empty).enabled is False
    partial = retail.load_retail_config(
        Settings(
            compass_retail_run_scope='{"tenant_id":"x"}',
            compass_retail_run_readonly_dsn=SecretStr(""),
        )
    )
    assert partial.error == "retail_config_incomplete"
    scope = json.dumps(
        {
            "tenant_id": str(uuid4()),
            "workspace_id": str(uuid4()),
            "retail_tenant_id": 101,
            "release": "retail-dev-test",
            "digest": DIGEST,
            "role": "retail_a_east",
            "schema": "core",
        }
    )
    loaded = retail.load_retail_config(
        Settings(
            compass_retail_run_scope=scope,
            compass_retail_run_readonly_dsn=SecretStr("postgresql://readonly/test"),
        )
    )
    assert loaded.enabled is True
    assert loaded.binding is not None and loaded.binding.retail_tenant_id == 101


def test_artifact_escapes_formula_and_enforces_limits() -> None:
    days = retail.DateRange(start=retail.date(2025, 11, 17), end=retail.date(2025, 11, 24))
    result = retail.RetailQueryResult(
        status="ok",
        dimension="product",
        period=days,
        compare=None,
        channel_code="POS",
        rows=(retail.RetailRow("SPU1", "=SUM(A1)", 100, None, None),),
        total_paid_cent=100,
    )
    file = artifact.build_file(uuid4(), result)
    assert file.status == "ready"
    text = base64.b64decode(file.content_base64).decode("utf-8-sig")
    assert "'=SUM(A1)" in text
    assert ",100,," in text
    assert artifact.build_file(uuid4(), None).status == "unavailable"
    too_many = retail.RetailQueryResult(
        status="ok",
        dimension="product",
        period=days,
        compare=None,
        channel_code="POS",
        rows=tuple(retail.RetailRow(f"SPU{i}", "x", 1, None, None) for i in range(201)),
        total_paid_cent=201,
    )
    assert artifact.build_file(uuid4(), too_many).status == "unavailable"


# -- HTTP endpoint -----------------------------------------------------------


TOKEN = "agent-test-service-token"


def headers_for(context: TrustedContext) -> dict[str, str]:
    raw = context.model_dump_json().encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return {"Authorization": f"Bearer {TOKEN}", "X-Compass-Context": encoded}


def run_body(selection: dict | None = None) -> dict:
    return {
        "request_id": str(uuid4()),
        "question": "比较两段渠道实付",
        "history": [],
        "selection": selection or {"mode": "auto"},
    }


class StubExecutor:
    def __init__(self, hold: float = 0.0) -> None:
        self.calls = 0
        self.hold = hold

    async def run(self, command, context, control, emit, observation=None):
        self.calls += 1
        await emit(RunStepStarted(step_id=uuid4(), index=1))
        await emit(
            RunToolStarted(
                step_id=uuid4(), tool_call_id="call-1", tool_name="retail_sales", summary="渠道汇总"
            )
        )
        if self.hold:
            await asyncio.sleep(self.hold)
        await emit(
            RunToolFinished(step_id=uuid4(), tool_call_id="call-1", status="ok", summary="渠道汇总")
        )
        return control.commit(RunCompleted(final_answer="已完成", file=AnalysisFileNone()))


def test_run_stream_emits_envelope_and_ordered_events() -> None:
    previous = getattr(app.state, "agent_executor", None)
    previous_registry = getattr(app.state, "run_registry", None)
    app.state.agent_executor = StubExecutor()
    app.state.run_registry = RunRegistry()
    context = context_for(tenant_id=uuid4(), workspace_id=uuid4())
    try:
        with TestClient(app) as client:
            with client.stream(
                "POST",
                "/v1/analysis/runs",
                headers=headers_for(context),
                json=run_body(),
            ) as response:
                assert response.status_code == 200
                assert response.headers["cache-control"] == "private, no-store"
                assert response.headers["content-type"].startswith("text/event-stream")
                assert UUID(response.headers["x-compass-run-id"])
                text = "".join(response.iter_text())
        frames = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
        assert frames[0]["protocol"] == "compass.run"
        assert frames[0]["version"] == 1
        assert frames[0]["event"]["type"] == "run.started"
        assert [frame["seq"] for frame in frames] == list(range(1, len(frames) + 1))
        assert {frame["run_id"] for frame in frames} == {frames[0]["run_id"]}
        assert {frame["request_id"] for frame in frames} == {frames[0]["request_id"]}
        assert frames[-1]["event"]["type"] == "run.finished"
        assert frames[-1]["event"]["result"]["status"] == "completed"
        assert frames[-1]["event"]["result"]["final_answer"] == "已完成"
    finally:
        app.state.agent_executor = previous
        app.state.run_registry = previous_registry


def test_run_requires_service_identity_and_tenant_scope() -> None:
    context = context_for(tenant_id=uuid4(), workspace_id=uuid4())
    with TestClient(app) as client:
        assert client.post("/v1/analysis/runs", json=run_body()).status_code == 401
        platform = TrustedContext(
            actor_user_id=uuid4(),
            scope=PlatformScope(kind="platform"),
            purpose="chat",
        )
        assert (
            client.post(
                "/v1/analysis/runs", headers=headers_for(platform), json=run_body()
            ).status_code
            == 403
        )
        assert context.scope is not None


def test_cancel_ack_owner_scope_and_repeat() -> None:
    registry = RunRegistry()
    context = context_for(tenant_id=uuid4(), workspace_id=uuid4())
    previous_registry = getattr(app.state, "run_registry", None)
    app.state.run_registry = registry
    control = registry.register(owner_for(context))
    try:
        with TestClient(app) as client:
            accepted = client.post(
                f"/v1/analysis/runs/{control.id}/cancel", headers=headers_for(context), json={}
            )
            assert accepted.status_code == 202
            assert accepted.json() == {"run_id": str(control.id), "status": "accepted"}
            other = context_for(tenant_id=uuid4(), workspace_id=uuid4())
            denied = client.post(
                f"/v1/analysis/runs/{control.id}/cancel", headers=headers_for(other), json={}
            )
            assert denied.status_code == 404
            control.commit(RunFailed(error_code="internal_error", message="x"))
            registry.finish(control)
            repeat = client.post(
                f"/v1/analysis/runs/{control.id}/cancel", headers=headers_for(context), json={}
            )
            assert repeat.status_code == 200
            assert repeat.json()["status"] == "already_terminal"
            assert repeat.json()["terminal_status"] == "canceled"
            missing = client.post(
                f"/v1/analysis/runs/{uuid4()}/cancel", headers=headers_for(context), json={}
            )
            assert missing.status_code == 404
    finally:
        app.state.run_registry = previous_registry


def test_legacy_chat_post_is_gone() -> None:
    with TestClient(app) as client:
        assert client.post("/v1/models/calls", json={}).status_code == 404


def test_registry_capacity_returns_429() -> None:
    registry = RunRegistry(max_active=1)
    previous_registry = getattr(app.state, "run_registry", None)
    app.state.run_registry = registry
    context = context_for(tenant_id=uuid4(), workspace_id=uuid4())
    registry.register(owner_for(context))
    try:
        with TestClient(app) as client:
            response = client.post(
                "/v1/analysis/runs", headers=headers_for(context), json=run_body()
            )
            assert response.status_code == 429
            assert response.json()["error"]["code"] == "too_many_runs"
    finally:
        app.state.run_registry = previous_registry


def test_expired_run_commits_timeout() -> None:
    control = RunControl(owner=OwnerKey(uuid4(), uuid4(), uuid4()))
    control.deadline_at = 0
    result = control.commit(RunCompleted(final_answer="late", file=AnalysisFileNone()))
    assert result.status == "failed"
    assert result.error_code == "run_timeout"


def test_prompt_marks_missing_retail_tool() -> None:
    messages = initial_messages(
        AgentDefinition(), question="比较渠道", history=[], off_topic=False, tools_available=False
    )
    assert "未接入零售数据查询工具" in (messages[0].content or "")
    assert "<tool_call>" in (messages[0].content or "")
    with_tools = initial_messages(
        AgentDefinition(), question="比较渠道", history=[], off_topic=False, tools_available=True
    )
    assert "未接入零售数据查询工具" not in (with_tools[0].content or "")


def test_no_binding_uses_no_tools_and_guarded_prompt() -> None:
    harness = Harness(
        [response(text="当前未接入零售数据查询工具，无法查询经营数据。")], binding=False
    )
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert harness.query_calls == []
    generate = harness.models.inputs[-1]
    assert generate.tools == []
    assert "未接入零售数据查询工具" in (generate.messages[0].content or "")


def test_tool_call_markup_in_text_is_not_committed() -> None:
    harness = Harness(
        [response(text='<tool_call name="retail_sales">{"dimension":"channel"}</tool_call>')]
    )
    result = harness.run()
    assert isinstance(result, RunFailed)
    assert result.error_code == "provider_protocol_error"
    assert harness.query_calls == []
