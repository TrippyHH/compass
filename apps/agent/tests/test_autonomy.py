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
from compass_agent.runtime import adhoc, retail
from compass_agent.runtime.budget import AutonomyBudget, BudgetLimits
from compass_agent.runtime.context import AgentDefinition
from compass_agent.runtime.control import OwnerKey, RunControl, RunRegistry
from compass_agent.runtime.executor import AgentExecutor, RunCommand
from compass_agent.runtime.stop_policy import StopConfig
from compass_agent.schemas import (
    AnalysisConstraints,
    AnalysisFileNone,
    ChatMessage,
    GenerateInput,
    Intent,
    MainModelSelection,
    ModelRoute,
    ModelUsage,
    RoutingFeatures,
    RoutingMetrics,
    RunCompleted,
    RunFailed,
    RunHandoff,
    RunWaiting,
    TenantScope,
    ToolCall,
    ToolCallFunction,
    TrustedContext,
)
from fastapi.testclient import TestClient

PROVIDER_ID = uuid4()
DIGEST = "a" * 64
PERIOD = {"start": "2025-11-17", "end": "2025-11-24"}
COMPARE = {"start": "2025-11-24", "end": "2025-12-01"}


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


def todo(action: str, version: int, **kwargs: Any) -> ToolCall:
    arguments: dict[str, Any] = {"action": action, "expectedVersion": version}
    arguments.update(kwargs)
    return tool_call(f"todo-{action}-{version}-{uuid4().hex[:6]}", arguments, name="todo_write")


def submit(conclusion: str, claims: list[dict], sources: list[str]) -> ToolCall:
    return tool_call(
        f"submit-{uuid4().hex[:6]}",
        {"conclusion": conclusion, "claims": claims, "sourceQueryIds": sources},
        name="submit_analysis",
    )


def response(**kwargs: Any) -> SimpleNamespace:
    values = {
        "status": "completed",
        "text": "",
        "tool_calls": [],
        "finish_reason": "stop",
        "error_code": None,
        "continuation_token": None,
        "usage": ModelUsage(input_tokens=100, output_tokens=50),
    }
    values.update(kwargs)
    return SimpleNamespace(**values)


class FakeModels:
    def __init__(self, script: list[SimpleNamespace]) -> None:
        self.script = script
        self.prepared: list[dict] = []
        self.inputs: list[Any] = []

    def spec_for(self, state: Any) -> ModelSpec:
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


class SlowModels(FakeModels):
    async def run(self, prepared, **kwargs):
        await asyncio.sleep(1)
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


def channel_result(total: int = 2310889) -> retail.RetailQueryResult:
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
        total_paid_cent=total,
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
        rows=(retail.RetailRow("SPU3", "跑步鞋", 100000, 611199, 511199),),
        total_paid_cent=100000,
        total_compare_paid_cent=611199,
    )


def error_result(code: str = "query_failed") -> retail.RetailQueryResult:
    days = retail.DateRange(start=retail.date(2025, 11, 17), end=retail.date(2025, 11, 24))
    return retail.RetailQueryResult(
        status="error",
        dimension="channel",
        period=days,
        compare=None,
        channel_code=None,
        error_code=code,
    )


class Harness:
    def __init__(
        self,
        script: list[SimpleNamespace],
        *,
        results: dict[str, retail.RetailQueryResult] | None = None,
        query_script: list[retail.RetailQueryResult] | None = None,
        binding: bool = True,
        limits: BudgetLimits | None = None,
        stop_config: StopConfig | None = None,
        constraints: AnalysisConstraints | None = None,
        execution_timeout: float = 5.0,
        deadline_seconds: float | None = 180,
        showcase: str | None = None,
        models: FakeModels | None = None,
        adhoc_service: adhoc.AdhocQueryService | None = None,
    ) -> None:
        self.tenant_id = uuid4()
        self.workspace_id = uuid4()
        self.context = context_for(tenant_id=self.tenant_id, workspace_id=self.workspace_id)
        self.control = RunControl(owner=owner_for(self.context), deadline_seconds=deadline_seconds)
        self.models = models or FakeModels(script)
        self.results = results or {}
        self.query_script = list(query_script or [])
        self.query_calls: list[retail.PreparedRetailCall] = []
        self.route_calls: list[dict] = []
        self.constraints = constraints or AnalysisConstraints()
        self.showcase = showcase
        bindings = (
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

        async def route_selector(**kwargs):
            self.route_calls.append(kwargs)
            return selected()

        async def query_result(prepared, control):
            self.query_calls.append(prepared)
            if self.query_script:
                return self.query_script.pop(0)
            return self.results.get(prepared.params.dimension, channel_result())

        self.retail = retail.RetailService(
            retail.RetailConfig(
                binding=bindings,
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
            adhoc_service=adhoc_service,
            budget_limits=limits,
            stop_config=stop_config,
            execution_timeout=execution_timeout,
        )
        self.events: list[Any] = []

    async def emit(self, event: Any) -> None:
        self.events.append(event)

    def command(self, question: str = "比较两段渠道") -> RunCommand:
        return RunCommand(
            request_id=uuid4(),
            question=question,
            history=(),
            selection=MainModelSelection(mode="fixed", provider_id=PROVIDER_ID),
            constraints=self.constraints,
            showcase=self.showcase,
        )

    def run(self, question: str = "比较两段渠道"):
        return asyncio.run(
            self.executor.run(self.command(question), self.context, self.control, self.emit)
        )

    def observations(self, name: str) -> list[dict]:
        values = []
        for value in self.models.inputs:
            for message in value.messages:
                if (
                    message.role == "tool"
                    and message.content
                    and f'"tool":"{name}"' in message.content
                ):
                    try:
                        values.append(json.loads(message.content))
                    except ValueError:
                        continue
        return values

    def plan_events(self) -> list[Any]:
        return [event for event in self.events if event.type == "plan.updated"]


def test_direct_action_without_plan_still_completes() -> None:
    channel_args = {"dimension": "channel", "period": PERIOD, "compareTo": COMPARE}
    script = [
        response(tool_calls=[tool_call("c1", channel_args)], finish_reason="tool_calls"),
        response(text="渠道汇总已完成，POS 变化最大。"),
    ]
    harness = Harness(script)
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert result.plan is None
    assert len(harness.query_calls) == 1
    assert result.budget.steps_used == 2


def test_plan_required_rejects_business_tool_before_plan() -> None:
    channel_args = {"dimension": "channel", "period": PERIOD}
    script = [
        response(tool_calls=[tool_call("c0", channel_args)], finish_reason="tool_calls"),
        response(
            tool_calls=[todo("replace", 0, items=[{"id": "T1", "title": "查询渠道汇总"}])],
            finish_reason="tool_calls",
        ),
        response(tool_calls=[todo("select", 1, todoId="T1")], finish_reason="tool_calls"),
        response(tool_calls=[tool_call("c1", channel_args)], finish_reason="tool_calls"),
        response(text="渠道结果已按计划核对。"),
    ]
    harness = Harness(script, constraints=AnalysisConstraints(plan="required", max_steps=8))
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert len(harness.query_calls) == 1
    observations = harness.observations("retail_sales")
    assert observations[0]["errorCode"] == "plan_required"
    assert result.plan is not None and result.plan.total == 1
    plan_events = harness.plan_events()
    assert [event.accepted for event in plan_events] == [True, True]


def test_mid_run_plan_reuses_existing_observation() -> None:
    channel_args = {"dimension": "channel", "period": PERIOD}
    product_args = {**channel_args, "dimension": "product", "channelCode": "POS"}
    script = [
        response(tool_calls=[tool_call("c1", channel_args)], finish_reason="tool_calls"),
        response(
            tool_calls=[
                todo(
                    "replace",
                    0,
                    items=[
                        {"id": "T1", "title": "查询渠道汇总"},
                        {"id": "T2", "title": "拆解商品", "dependsOn": ["T1"]},
                    ],
                )
            ],
            finish_reason="tool_calls",
        ),
        response(tool_calls=[todo("select", 1, todoId="T2")], finish_reason="tool_calls"),
        response(tool_calls=[todo("select", 1, todoId="T1")], finish_reason="tool_calls"),
        response(tool_calls=[todo("complete", 2, todoId="T1")], finish_reason="tool_calls"),
        response(tool_calls=[todo("select", 3, todoId="T2")], finish_reason="tool_calls"),
        response(tool_calls=[tool_call("c2", product_args)], finish_reason="tool_calls"),
        response(text="渠道与商品已核对。"),
    ]
    harness = Harness(
        script,
        results={"channel": channel_result(), "product": product_result()},
        constraints=AnalysisConstraints(max_steps=10),
    )
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert len(harness.query_calls) == 2
    assert result.plan is not None and result.plan.version == 4
    assert [item.status for item in result.plan.items] == ["completed", "in_progress"]


def test_plan_version_conflict_keeps_previous_plan() -> None:
    script = [
        response(
            tool_calls=[todo("replace", 0, items=[{"id": "T1", "title": "查询"}])],
            finish_reason="tool_calls",
        ),
        response(
            tool_calls=[todo("replace", 0, items=[{"id": "T9", "title": "另一版"}])],
            finish_reason="tool_calls",
        ),
        response(text="计划冲突已读取。"),
    ]
    harness = Harness(script)
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert result.plan is not None and result.plan.version == 1
    assert [item.id for item in result.plan.items] == ["T1"]
    rejected = [event for event in harness.plan_events() if not event.accepted]
    assert rejected and rejected[0].plan is not None
    assert rejected[0].plan.version == 1
    assert rejected[0].message


def test_dependency_unmet_select_dispatches_no_tool() -> None:
    channel_args = {"dimension": "channel", "period": PERIOD}
    script = [
        response(
            tool_calls=[
                todo(
                    "replace",
                    0,
                    items=[
                        {"id": "T1", "title": "查询渠道"},
                        {"id": "T2", "title": "拆解商品", "dependsOn": ["T1"]},
                    ],
                )
            ],
            finish_reason="tool_calls",
        ),
        response(tool_calls=[todo("select", 1, todoId="T2")], finish_reason="tool_calls"),
        response(tool_calls=[todo("select", 1, todoId="T1")], finish_reason="tool_calls"),
        response(tool_calls=[tool_call("c1", channel_args)], finish_reason="tool_calls"),
        response(tool_calls=[todo("complete", 2, todoId="T1")], finish_reason="tool_calls"),
        response(text="依赖顺序已确认。"),
    ]
    harness = Harness(
        script, results={"channel": channel_result()}, constraints=AnalysisConstraints(max_steps=8)
    )
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert len(harness.query_calls) == 1
    assert result.plan is not None
    assert [item.status for item in result.plan.items] == ["completed", "pending"]
    rejected = [event for event in harness.plan_events() if not event.accepted]
    assert rejected and "依赖未完成" in rejected[0].message


def test_skip_requires_reason_and_marks_terminal() -> None:
    script = [
        response(
            tool_calls=[
                todo(
                    "replace",
                    0,
                    items=[
                        {"id": "T1", "title": "查询渠道"},
                        {"id": "T2", "title": "不再需要的对比"},
                    ],
                )
            ],
            finish_reason="tool_calls",
        ),
        response(tool_calls=[todo("skip", 1, todoId="T2")], finish_reason="tool_calls"),
        response(
            tool_calls=[todo("skip", 1, todoId="T2", reason="用户未要求对比")],
            finish_reason="tool_calls",
        ),
        response(text="已跳过不需要的对比。"),
    ]
    harness = Harness(script)
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert result.plan is not None
    assert result.plan.items[1].status == "skipped"
    assert result.plan.items[1].reason == "用户未要求对比"
    rejected = [event for event in harness.plan_events() if not event.accepted]
    assert rejected and rejected[0].message


def test_completed_item_cannot_be_removed() -> None:
    channel_args = {"dimension": "channel", "period": PERIOD}
    script = [
        response(
            tool_calls=[todo("replace", 0, items=[{"id": "T1", "title": "查询渠道"}])],
            finish_reason="tool_calls",
        ),
        response(tool_calls=[todo("select", 1, todoId="T1")], finish_reason="tool_calls"),
        response(tool_calls=[tool_call("c1", channel_args)], finish_reason="tool_calls"),
        response(tool_calls=[todo("complete", 2, todoId="T1")], finish_reason="tool_calls"),
        response(
            tool_calls=[todo("replace", 3, items=[{"id": "T2", "title": "新计划"}])],
            finish_reason="tool_calls",
        ),
        response(text="已完成记录已保留。"),
    ]
    harness = Harness(script, constraints=AnalysisConstraints(max_steps=8))
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert result.plan is not None and result.plan.version == 3
    observations = harness.observations("todo_write")
    assert any(item.get("errorCode") == "plan_item_locked" for item in observations)


def test_step_completion_without_successful_result_is_rejected() -> None:
    script = [
        response(
            tool_calls=[todo("replace", 0, items=[{"id": "T1", "title": "查询渠道"}])],
            finish_reason="tool_calls",
        ),
        response(tool_calls=[todo("select", 1, todoId="T1")], finish_reason="tool_calls"),
        response(tool_calls=[todo("complete", 2, todoId="T1")], finish_reason="tool_calls"),
        response(text="尚未取得结果，先不确认。"),
    ]
    harness = Harness(script)
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert result.plan is not None and result.plan.items[0].status == "in_progress"
    verifications = [event for event in harness.events if event.type == "verification.finished"]
    assert verifications and verifications[0].layer == "tool_result"


def test_conclusion_amount_mismatch_then_corrected() -> None:
    channel_args = {"dimension": "channel", "period": PERIOD, "compareTo": COMPARE}
    correct = {
        "kind": "total_amount",
        "amountCent": 2310889,
        "period": PERIOD,
    }
    script = [
        response(
            tool_calls=[todo("replace", 0, items=[{"id": "T1", "title": "核对渠道金额"}])],
            finish_reason="tool_calls",
        ),
        response(tool_calls=[todo("select", 1, todoId="T1")], finish_reason="tool_calls"),
        response(tool_calls=[tool_call("c1", channel_args)], finish_reason="tool_calls"),
        response(
            tool_calls=[
                submit(
                    "POS 渠道实付下降。",
                    [{**correct, "amountCent": 1}],
                    ["c1"],
                )
            ],
            finish_reason="tool_calls",
        ),
        response(
            tool_calls=[submit("POS 渠道实付 23,108.89 元。", [correct], ["c1"])],
            finish_reason="tool_calls",
        ),
    ]
    harness = Harness(script, constraints=AnalysisConstraints(max_steps=8))
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert result.final_answer.startswith("POS")
    assert len(result.verified) == 1
    verifications = [event for event in harness.events if event.type == "verification.finished"]
    assert [event.status for event in verifications] == ["failed", "ok"]
    assert verifications[0].layer == "tool_result"


def test_compare_period_claims_use_compare_amounts() -> None:
    channel_args = {"dimension": "channel", "period": PERIOD, "compareTo": COMPARE}
    script = [
        response(tool_calls=[tool_call("c1", channel_args)], finish_reason="tool_calls"),
        response(
            tool_calls=[
                submit(
                    "本周渠道实付与排名。",
                    [
                        {
                            "kind": "total_amount",
                            "amountCent": 1423596,
                            "period": COMPARE,
                        },
                        {
                            "kind": "channel_amount",
                            "channelCode": "POS",
                            "amountCent": 543596,
                            "period": COMPARE,
                        },
                        {
                            "kind": "channel_ranking",
                            "ranking": ["POS", "TMALL"],
                            "period": COMPARE,
                        },
                    ],
                    ["c1"],
                )
            ],
            finish_reason="tool_calls",
        ),
    ]
    harness = Harness(script)
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert len(result.verified) == 3


def test_period_mismatch_lists_available_windows() -> None:
    channel_args = {"dimension": "channel", "period": PERIOD, "compareTo": COMPARE}
    script = [
        response(tool_calls=[tool_call("c1", channel_args)], finish_reason="tool_calls"),
        response(
            tool_calls=[
                submit(
                    "错误时窗。",
                    [
                        {
                            "kind": "total_amount",
                            "amountCent": 1,
                            "period": {"start": "2025-01-01", "end": "2025-01-08"},
                        }
                    ],
                    ["c1"],
                )
            ],
            finish_reason="tool_calls",
        ),
        response(text="已核对来源时窗。"),
    ]
    harness = Harness(script)
    harness.run()
    verification = [event for event in harness.events if event.type == "verification.finished"][0]
    assert "可用时窗" in verification.reason
    assert "2025-11-24~2025-12-01" in verification.reason


def test_conclusion_source_query_must_exist() -> None:
    channel_args = {"dimension": "channel", "period": PERIOD}
    script = [
        response(tool_calls=[tool_call("c1", channel_args)], finish_reason="tool_calls"),
        response(
            tool_calls=[
                submit(
                    "渠道金额说明。",
                    [{"kind": "total_amount", "amountCent": 2310889, "period": PERIOD}],
                    ["missing"],
                )
            ],
            finish_reason="tool_calls",
        ),
        response(text="来源不完整，先不提交数字。"),
    ]
    harness = Harness(script)
    result = harness.run()
    assert isinstance(result, RunCompleted)
    verification = [event for event in harness.events if event.type == "verification.finished"][0]
    assert verification.layer == "rule"
    assert verification.reason_code == "source_query_invalid"
    assert "可用来源" in verification.reason
    assert "c1" in verification.reason


def test_plain_answer_with_money_requires_submit_analysis() -> None:
    channel_args = {"dimension": "channel", "period": PERIOD}
    claim = {"kind": "total_amount", "amountCent": 2310889, "period": PERIOD}
    script = [
        response(tool_calls=[tool_call("c1", channel_args)], finish_reason="tool_calls"),
        response(text="渠道实付合计 23,108.89 元。"),
        response(
            tool_calls=[submit("渠道实付合计 23,108.89 元。", [claim], ["c1"])],
            finish_reason="tool_calls",
        ),
    ]
    harness = Harness(script)
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert len(result.verified) == 1
    injected = [
        message.content
        for value in harness.models.inputs
        for message in value.messages
        if message.role == "user" and message.content and "submit_analysis" in message.content
    ]
    assert injected


def test_recoverable_failure_refines_plan_and_keeps_completed_item() -> None:
    channel_args = {"dimension": "channel", "period": PERIOD}
    product_args = {**channel_args, "dimension": "product", "channelCode": "POS"}
    script = [
        response(
            tool_calls=[
                todo(
                    "replace",
                    0,
                    items=[
                        {"id": "T1", "title": "查询渠道"},
                        {"id": "T2", "title": "拆解商品", "dependsOn": ["T1"]},
                    ],
                )
            ],
            finish_reason="tool_calls",
        ),
        response(tool_calls=[todo("select", 1, todoId="T1")], finish_reason="tool_calls"),
        response(tool_calls=[tool_call("c1", channel_args)], finish_reason="tool_calls"),
        response(tool_calls=[todo("complete", 2, todoId="T1")], finish_reason="tool_calls"),
        response(tool_calls=[todo("select", 3, todoId="T2")], finish_reason="tool_calls"),
        response(tool_calls=[tool_call("c2", product_args)], finish_reason="tool_calls"),
        response(
            tool_calls=[
                todo(
                    "replace",
                    4,
                    items=[
                        {"id": "T1", "title": "查询渠道"},
                        {"id": "T2", "title": "用同一时窗重查商品", "dependsOn": ["T1"]},
                    ],
                )
            ],
            finish_reason="tool_calls",
        ),
        response(tool_calls=[todo("select", 5, todoId="T2")], finish_reason="tool_calls"),
        response(tool_calls=[tool_call("c3", product_args)], finish_reason="tool_calls"),
        response(tool_calls=[todo("complete", 6, todoId="T2")], finish_reason="tool_calls"),
        response(
            tool_calls=[
                submit(
                    "POS 商品实付 1,000.00 元。",
                    [
                        {
                            "kind": "product_amount",
                            "amountCent": 100000,
                            "channelCode": "SPU3",
                            "period": PERIOD,
                        }
                    ],
                    ["c3"],
                )
            ],
            finish_reason="tool_calls",
        ),
    ]
    harness = Harness(
        script,
        results={"channel": channel_result(), "product": error_result("query_failed")},
        query_script=[channel_result(), error_result("query_failed"), product_result()],
        constraints=AnalysisConstraints(max_steps=20),
    )
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert len(harness.query_calls) == 3
    assert result.plan is not None
    statuses = {item.id: item.status for item in result.plan.items}
    assert statuses == {"T1": "completed", "T2": "completed"}


def test_consecutive_execution_failures_stop() -> None:
    periods = [
        {"start": "2025-11-01", "end": "2025-11-02"},
        {"start": "2025-11-02", "end": "2025-11-03"},
        {"start": "2025-11-03", "end": "2025-11-04"},
    ]
    script = [
        response(
            tool_calls=[tool_call(f"c{index}", {"dimension": "channel", "period": period})],
            finish_reason="tool_calls",
        )
        for index, period in enumerate(periods)
    ]
    harness = Harness(script, results={"channel": error_result("query_failed")})
    result = harness.run()
    assert isinstance(result, RunFailed)
    assert result.stop_reason == "consecutive_failures"
    assert "最后一次失败原因" in result.message
    assert "query_failed" in result.message
    assert len(harness.query_calls) == 3


def test_repeated_identical_call_stops_before_dispatch() -> None:
    channel_args = {"dimension": "channel", "period": PERIOD}
    script = [
        response(tool_calls=[tool_call(f"c{index}", channel_args)], finish_reason="tool_calls")
        for index in range(3)
    ]
    harness = Harness(script)
    result = harness.run()
    assert isinstance(result, RunFailed)
    assert result.stop_reason == "repeated_call"
    assert len(harness.query_calls) == 2


def test_title_only_plan_rewrites_count_as_no_progress() -> None:
    script = []
    for version in range(4):
        script.append(
            response(
                tool_calls=[
                    todo(
                        "replace",
                        version,
                        items=[
                            {"id": "T1", "title": f"查询渠道 v{version}"},
                            {"id": "T2", "title": "拆解商品"},
                        ],
                    )
                ],
                finish_reason="tool_calls",
            )
        )
    harness = Harness(script, stop_config=StopConfig(max_steps_without_progress=3))
    result = harness.run()
    assert isinstance(result, RunFailed)
    assert result.stop_reason == "no_progress"
    assert len(harness.query_calls) == 0
    assert len(harness.models.prepared) == 4


def test_step_budget_stops_after_configured_rounds() -> None:
    channel_args = {"dimension": "channel", "period": PERIOD}
    script = [response(tool_calls=[tool_call("c1", channel_args)], finish_reason="tool_calls")]
    harness = Harness(script, constraints=AnalysisConstraints(max_steps=1))
    result = harness.run()
    assert isinstance(result, RunFailed)
    assert result.error_code == "step_budget_exhausted"
    assert result.budget.steps_used == 1
    assert len(harness.query_calls) == 1


def test_tool_budget_is_checked_before_second_dispatch() -> None:
    channel_args = {"dimension": "channel", "period": PERIOD}
    product_args = {**channel_args, "dimension": "product", "channelCode": "POS"}
    script = [
        response(
            tool_calls=[
                tool_call("c1", channel_args),
                tool_call("c2", product_args),
            ],
            finish_reason="tool_calls",
        )
    ]
    harness = Harness(
        script,
        limits=BudgetLimits(max_tool_calls=1),
        results={"channel": channel_result(), "product": product_result()},
    )
    result = harness.run()
    assert isinstance(result, RunFailed)
    assert result.error_code == "tool_budget_exhausted"
    assert len(harness.query_calls) == 1


def test_token_budget_rejects_before_model_dispatch() -> None:
    harness = Harness([], limits=BudgetLimits(max_tokens=2000))
    result = harness.run()
    assert isinstance(result, RunFailed)
    assert result.error_code == "token_budget_exhausted"
    assert harness.models.prepared == []


def test_cost_budget_rejects_before_model_dispatch() -> None:
    harness = Harness(
        [],
        limits=BudgetLimits(micros_per_1k_tokens=10_000, max_cost_micros=100),
    )
    result = harness.run()
    assert isinstance(result, RunFailed)
    assert result.error_code == "cost_budget_exhausted"
    assert harness.models.prepared == []


def test_missing_usage_keeps_reservation_and_is_counted() -> None:
    channel_args = {"dimension": "channel", "period": PERIOD}
    script = [
        response(
            tool_calls=[tool_call("c1", channel_args)],
            finish_reason="tool_calls",
            usage=None,
        ),
        response(text="查询已完成。", usage=None),
    ]
    harness = Harness(script)
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert result.budget.unknown_usage_calls == 2
    assert result.budget.tokens_used > 0


def test_execution_timeout_is_not_reported_as_canceled() -> None:
    harness = Harness([response(text="too late")], execution_timeout=0.05)
    harness.executor.models = SlowModels([response(text="too late")])
    result = harness.run()
    assert isinstance(result, RunFailed)
    assert result.error_code == "execution_timeout"
    assert result.stop_reason == "execution_timeout"


def test_evidence_conflict_hands_off_to_human() -> None:
    channel_args = {"dimension": "channel", "period": PERIOD}
    claim = {"kind": "total_amount", "amountCent": 2310889, "period": PERIOD}
    script = [
        response(tool_calls=[tool_call("c1", channel_args)], finish_reason="tool_calls"),
        response(tool_calls=[tool_call("c2", channel_args)], finish_reason="tool_calls"),
        response(
            tool_calls=[submit("两段渠道金额一致。", [claim], ["c1", "c2"])],
            finish_reason="tool_calls",
        ),
        response(text="不应继续。"),
    ]
    harness = Harness(
        script,
        stop_config=StopConfig(handoff_on=frozenset({"evidence_conflict"})),
        query_script=[channel_result(), channel_result(total=2310890)],
    )
    result = harness.run()
    assert isinstance(result, RunHandoff)
    assert result.reason == "manual_review"
    assert result.plan is None
    assert len(harness.models.prepared) == 3


# -- 受控临时查数 -------------------------------------------------------------


def adhoc_service(
    query_impl=None,
    catalog_impl=None,
    *,
    binding: retail.RetailBinding | None = None,
    max_rows: int = 50,
    max_bytes: int = 4096,
) -> tuple[adhoc.AdhocQueryService, TrustedContext]:
    tenant_id = binding.tenant_id if binding else uuid4()
    workspace_id = binding.workspace_id if binding else uuid4()
    context = context_for(tenant_id=tenant_id, workspace_id=workspace_id)
    service = retail.RetailService(
        retail.RetailConfig(
            binding=binding,
            dsn="postgresql://readonly/test" if binding else None,
        )
    )
    return (
        adhoc.AdhocQueryService(
            service,
            query_impl=query_impl,
            catalog_impl=catalog_impl,
            max_rows=max_rows,
            max_bytes=max_bytes,
        ),
        context,
    )


def binding_for(context: TrustedContext) -> retail.RetailBinding:
    scope = context.scope
    assert isinstance(scope, TenantScope)
    return retail.RetailBinding(
        tenant_id=scope.tenant_id,
        workspace_id=scope.workspace_id,
        retail_tenant_id=101,
        release="retail-dev-test",
        digest=DIGEST,
        role="retail_a_east",
        schema="core",
    )


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("select 1", "select 1"),
        ("SELECT * FROM core.channel;", "SELECT * FROM core.channel"),
        ("with x as (select 1) select * from x", "with x as (select 1) select * from x"),
        ("select 'a;b' as value", "select 'a;b' as value"),
        ("select 1 -- ; drop table x", "select 1 -- ; drop table x"),
    ],
)
def test_validate_sql_accepts_single_select(sql: str, expected: str) -> None:
    assert adhoc.validate_sql(sql) == expected


@pytest.mark.parametrize(
    "sql",
    [
        "select 1; drop table core.channel",
        "select 1;select 2",
        "delete from core.channel",
        "update core.channel set channel_code = 'X'",
        "select * into backup from core.channel",
        "select pg_read_file('/etc/passwd')",
        "insert into core.channel values (1)",
        "copy core.channel to '/tmp/x'",
    ],
)
def test_validate_sql_rejects_writes_and_multiple_statements(sql: str) -> None:
    with pytest.raises(adhoc.AdhocError) as captured:
        adhoc.validate_sql(sql)
    assert captured.value.code == "invalid_sql"


def test_catalog_groups_tables_and_columns() -> None:
    context = context_for(tenant_id=uuid4(), workspace_id=uuid4())
    binding = binding_for(context)

    async def catalog_impl(binding_value):
        return [
            ("channel", "channel_id", "smallint"),
            ("channel", "channel_code", "character varying"),
            ("spu", "spu_code", "character varying"),
        ]

    service, context = adhoc_service(catalog_impl=catalog_impl, binding=binding)
    result = asyncio.run(service.catalog(context))
    assert result.schema_name == "core"
    assert [table.name for table in result.tables] == ["channel", "spu"]
    assert [column.name for column in result.tables[0].columns] == [
        "channel_id",
        "channel_code",
    ]


def test_adhoc_query_limits_rows_and_values() -> None:
    context = context_for(tenant_id=uuid4(), workspace_id=uuid4())
    binding = binding_for(context)

    async def query_impl(binding_value, sql, max_rows):
        return (
            [("channel_code", 1043)],
            [("X" * 300,)] + [(f"R{index}",) for index in range(60)],
            False,
        )

    service, context = adhoc_service(query_impl=query_impl, binding=binding)
    result = asyncio.run(service.query(context, "select channel_code from core.channel"))
    assert result.row_count == 50
    assert result.truncated is True
    assert len(result.rows[0][0]) == 200


def test_adhoc_query_rejects_oversized_result() -> None:
    context = context_for(tenant_id=uuid4(), workspace_id=uuid4())
    binding = binding_for(context)
    columns = [(f"column_{index}", 1043) for index in range(32)]
    row = tuple("Y" * 200 for _ in range(32))

    async def query_impl(binding_value, sql, max_rows):
        return columns, [row], False

    service, context = adhoc_service(query_impl=query_impl, binding=binding)
    result = asyncio.run(service.query(context, "select * from core.channel"))
    assert result.row_count == 0
    assert result.truncated is True
    assert len(result.columns) == 32


def test_retail_sql_tool_returns_bounded_rows() -> None:
    async def query_impl(binding_value, sql, max_rows):
        return [("channel_code", 1043)], [("POS",), ("TMALL",)], False

    script = [
        response(
            tool_calls=[
                tool_call(
                    "sql1", {"sql": "select channel_code from core.channel"}, name="retail_sql"
                )
            ],
            finish_reason="tool_calls",
        ),
        response(text="临时查询返回两个渠道。"),
    ]
    harness = Harness(script)
    harness.executor.adhoc = adhoc.AdhocQueryService(harness.retail, query_impl=query_impl)
    result = harness.run()
    assert isinstance(result, RunCompleted)
    observations = harness.observations("retail_sql")
    assert observations[0]["rowCount"] == 2
    finished = [event for event in harness.events if event.type == "tool.finished"]
    assert finished[0].status == "ok"


def test_retail_sql_tool_rejects_write_before_connect() -> None:
    script = [
        response(
            tool_calls=[tool_call("sql1", {"sql": "delete from core.channel"}, name="retail_sql")],
            finish_reason="tool_calls",
        ),
        response(text="写操作被拒绝，继续只读分析。"),
    ]
    harness = Harness(script)
    result = harness.run()
    assert isinstance(result, RunCompleted)
    observations = harness.observations("retail_sql")
    assert observations[0]["errorCode"] == "invalid_sql"


TOKEN = "agent-test-service-token"


def headers_for(context: TrustedContext) -> dict[str, str]:
    raw = context.model_dump_json().encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return {"Authorization": f"Bearer {TOKEN}", "X-Compass-Context": encoded}


def test_adhoc_http_endpoints_are_authorized_and_bounded() -> None:
    async def catalog_impl(binding_value):
        return [("channel", "channel_code", "character varying")]

    async def query_impl(binding_value, sql, max_rows):
        return [("channel_code", 1043)], [("POS",)], False

    context = context_for(tenant_id=uuid4(), workspace_id=uuid4())
    binding = binding_for(context)
    service, _ = adhoc_service(catalog_impl=catalog_impl, query_impl=query_impl, binding=binding)
    harness = Harness([])
    harness.executor.adhoc = service
    previous_executor = getattr(app.state, "agent_executor", None)
    previous_registry = getattr(app.state, "run_registry", None)
    app.state.agent_executor = harness.executor
    app.state.run_registry = RunRegistry()
    try:
        with TestClient(app) as client:
            catalog = client.get("/v1/analysis/retail/catalog", headers=headers_for(context))
            assert catalog.status_code == 200
            assert catalog.json()["tables"][0]["name"] == "channel"
            assert catalog.headers["cache-control"] == "private, no-store"
            queried = client.post(
                "/v1/analysis/retail/query",
                headers=headers_for(context),
                json={"sql": "select channel_code from core.channel"},
            )
            assert queried.status_code == 200
            assert queried.json()["rows"] == [["POS"]]
            rejected = client.post(
                "/v1/analysis/retail/query",
                headers=headers_for(context),
                json={"sql": "delete from core.channel"},
            )
            assert rejected.status_code == 422
            assert rejected.json()["error"]["code"] == "invalid_sql"
            other = context_for(tenant_id=uuid4(), workspace_id=uuid4())
            unavailable = client.get("/v1/analysis/retail/catalog", headers=headers_for(other))
            assert unavailable.status_code == 409
            assert unavailable.json()["error"]["code"] == "retail_unavailable"
            assert client.get("/v1/analysis/retail/catalog").status_code == 401
    finally:
        app.state.agent_executor = previous_executor
        app.state.run_registry = previous_registry


def test_run_start_accepts_constraints_and_reports_plan_mode(monkeypatch) -> None:
    # 本用例只验证请求约束和事件，不依赖 PostgreSQL。
    from compass_agent import run_api

    monkeypatch.setattr(run_api, "_durable", lambda _request: None)

    class ConstraintsExecutor:
        async def run(self, command, context, control, emit, observation=None):
            return control.commit(RunCompleted(final_answer="无计划回答。", file=retail_none()))

    previous_executor = getattr(app.state, "agent_executor", None)
    previous_registry = getattr(app.state, "run_registry", None)
    app.state.agent_executor = ConstraintsExecutor()
    app.state.run_registry = RunRegistry()
    context = context_for(tenant_id=uuid4(), workspace_id=uuid4())
    try:
        with TestClient(app) as client:
            body = {
                "request_id": str(uuid4()),
                "question": "先列计划再比较渠道",
                "history": [],
                "selection": {"mode": "auto"},
                "constraints": {"plan": "auto", "max_steps": 20, "timeout_seconds": 120},
            }
            with client.stream(
                "POST", "/v1/analysis/runs", headers=headers_for(context), json=body
            ) as response:
                assert response.status_code == 200
                text = "".join(response.iter_text())
        frames = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
        assert frames[0]["event"]["plan_mode"] == "required"
        assert frames[0]["event"]["max_steps"] == 20
        assert frames[0]["event"]["timeout_seconds"] == 120
    finally:
        app.state.agent_executor = previous_executor
        app.state.run_registry = previous_registry


def retail_none():
    from compass_agent.schemas import AnalysisFileNone

    return AnalysisFileNone()


def test_unlimited_steps_and_deadline_are_supported() -> None:
    control = RunControl(owner=OwnerKey(uuid4(), uuid4(), uuid4()), deadline_seconds=None)
    assert control.expired() is False
    assert control.remaining_seconds() == float("inf")
    assert (
        control.commit(RunCompleted(final_answer="ok", file=AnalysisFileNone())).status
        == "completed"
    )

    budget = AutonomyBudget(BudgetLimits(max_steps=None))
    for _ in range(25):
        budget.admit_step()
    assert budget.steps_used == 25
    assert budget.snapshot().steps_limit is None


def test_unlimited_rounds_can_exceed_twenty_steps() -> None:
    start = retail.date(2025, 11, 1)
    script = []
    for offset in range(21):
        day = start + timedelta(days=offset)
        script.append(
            response(
                tool_calls=[
                    tool_call(
                        f"c{offset}",
                        {
                            "dimension": "channel",
                            "period": {
                                "start": day.isoformat(),
                                "end": (day + timedelta(days=1)).isoformat(),
                            },
                        },
                    )
                ],
                finish_reason="tool_calls",
            )
        )
    script.append(response(text="二十一步之后仍然完成。"))
    harness = Harness(
        script,
        constraints=AnalysisConstraints(max_steps=None, timeout_seconds=None),
        limits=BudgetLimits(max_steps=None, max_tool_calls=40, max_tokens=10_000_000),
        deadline_seconds=None,
    )
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert result.budget.steps_used == 22
    assert len(harness.query_calls) == 21


def test_budget_settles_logical_usage_once() -> None:
    budget = AutonomyBudget(BudgetLimits(max_tokens=1_000_000))
    reservation = budget.reserve_model(2000)
    budget.settle_model(
        reservation,
        ModelUsage(input_tokens=300, output_tokens=120, reasoning_tokens=30),
    )
    assert budget.tokens_used == 450
    assert budget.unknown_usage_calls == 0
    # 已结算的预留不重复计入下一次准入。
    assert budget.reserve_model(2000).tokens > 0


def test_adhoc_tool_timeout_is_distinct_from_cancel() -> None:
    async def slow_query(binding_value, sql, max_rows):
        await asyncio.sleep(1)
        return [], [], False

    script = [
        response(
            tool_calls=[tool_call("sql1", {"sql": "select 1"}, name="retail_sql")],
            finish_reason="tool_calls",
        )
    ]
    harness = Harness(script, execution_timeout=0.05)
    harness.executor.adhoc = adhoc.AdhocQueryService(harness.retail, query_impl=slow_query)
    result = harness.run()
    assert isinstance(result, RunFailed)
    assert result.error_code == "execution_timeout"
    assert result.stop_reason == "execution_timeout"


class StubWorkflows:
    def __init__(self, outcome):
        self.outcome = outcome
        self.calls = 0

    def find_asset(self, context):
        return None

    async def run_weekly(self, context, control, periods, *, emit=None):
        self.calls += 1
        return self.outcome

    async def run_dynamic(self, context, control, periods, *, asset=None, emit=None):
        self.calls += 1
        return self.outcome

    async def run_budget(self, context, control, periods, *, emit=None):
        self.calls += 1
        return self.outcome


def test_weekly_showcase_bypasses_model_loop() -> None:
    from compass_agent.schemas import WorkflowUseView
    from compass_agent.workflows.service import WorkflowOutcome

    outcome = WorkflowOutcome(
        status="ok",
        report="## 本周概览\n- 测试",
        workflow=WorkflowUseView(mode="fixed", name="weekly_retail_review@1"),
        args={},
        entry_contract="weekly_retail_review@1",
        source="",
    )
    harness = Harness([], showcase="weekly_review")
    harness.executor.workflows = StubWorkflows(outcome)  # type: ignore[assignment]
    result = harness.run("按标准复盘方法生成周报")
    assert isinstance(result, RunCompleted)
    assert result.final_answer.startswith("## 本周概览")
    assert result.workflow is not None and result.workflow.mode == "fixed"
    assert harness.models.prepared == []


def test_budget_showcase_commits_waiting_terminal() -> None:
    from compass_agent.schemas import ProposalPeriod, RunProposalView, WorkflowUseView
    from compass_agent.workflows.service import WorkflowOutcome

    proposal = RunProposalView(
        proposal_id=uuid4(),
        title="课堂演示活动广告预算调整",
        activity="课堂演示活动",
        adjustment_cent=-5000,
        max_adjustment_cent=10000,
        baseline=ProposalPeriod(start="2025-11-17", end="2025-11-24"),
        current=ProposalPeriod(start="2025-11-24", end="2025-12-01"),
        channel_code="POS",
    )
    outcome = WorkflowOutcome(
        status="ok",
        report="提案",
        workflow=WorkflowUseView(mode="fixed", name="budget_proposal@1"),
        args={},
        entry_contract="budget_proposal@1",
        source="",
        proposal=proposal,
        wait_id=uuid4(),
    )
    harness = Harness([], showcase="budget_proposal")
    harness.executor.workflows = StubWorkflows(outcome)  # type: ignore[assignment]
    result = harness.run("生成广告预算调整提案")
    assert result.status == "waiting"
    assert result.proposal.channel_code == "POS"
    assert harness.models.prepared == []


def test_apply_budget_through_executor_returns_waiting_without_side_effect() -> None:
    harness = Harness(
        [
            response(
                tool_calls=[tool_call("budget-1", {"adjustmentCent": -5000}, name="apply_budget")],
                finish_reason="tool_calls",
            )
        ]
    )
    result = harness.run()
    assert isinstance(result, RunWaiting)
    assert result.approval is not None
    assert result.approval.tool_name == "apply_budget"
    assert harness.query_calls == []


def test_python_tool_registers_artifact_through_executor() -> None:
    encoded = (
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
        "/x8AAusB9Y9Zl1sAAAAASUVORK5CYII="
    )
    code = (
        "import base64\n"
        "from pathlib import Path\n"
        'result = {"sum": sum(data["values"])}\n'
        'Path("output").mkdir(exist_ok=True)\n'
        f'Path("output/chart.png").write_bytes(base64.b64decode("{encoded}"))\n'
    )
    harness = Harness(
        [
            response(
                tool_calls=[
                    tool_call(
                        "py-1",
                        {"code": code, "data": {"values": [1, 2, 3]}},
                        name="python_analysis",
                    )
                ],
                finish_reason="tool_calls",
            ),
            response(text="计算完成。"),
        ]
    )
    result = harness.run()
    assert isinstance(result, RunCompleted)
    assert len(result.artifacts) == 1
    assert result.artifacts[0].media_type == "image/png"
    assert "python_analysis" in [tool.function.name for tool in harness.models.inputs[-1].tools]


def test_workflow_start_failure_returns_specific_code() -> None:
    from compass_agent.workflows.service import WorkflowFlowError

    class FailingWorkflows(StubWorkflows):
        async def run_dynamic(self, context, control, periods, *, asset=None, emit=None):
            raise WorkflowFlowError("runner_unavailable", "工作流运行器不可用。")

    harness = Harness([], showcase="dynamic_workflow")
    harness.executor.workflows = FailingWorkflows(None)  # type: ignore[assignment]
    result = harness.run("渠道异动并拆解商品贡献")
    assert isinstance(result, RunFailed)
    assert result.error_code == "runner_unavailable"
    assert "运行器不可用" in result.message
