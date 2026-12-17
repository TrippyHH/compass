"""M2 runs through the M1 executor and reliable attempt boundary."""

import asyncio
import json
from dataclasses import replace
from datetime import date, timedelta
from typing import Any, cast

import pytest
from compass_agent.harness.autonomy import AutonomyBudget, AutonomyLimits
from compass_agent.harness.controlled_run import RETAIL_PLAN_PRESET
from compass_agent.llm.errors import RuntimeFailure
from compass_agent.llm.policy import LogicalPolicy
from compass_agent.models.errors import ModelError
from compass_agent.routing.dictionary import catalog, features_for
from compass_agent.routing.prompts import BUSINESS_PROMPT, MODE_PROMPTS, OFF_TOPIC_PROMPT
from compass_agent.runtime.control import OwnerKey, RunRegistry
from compass_agent.runtime.service import RunService
from compass_agent.schemas import Intent, ModelUsage, StreamExtension, ToolCall, ToolCallFunction
from compass_agent.settings import AutonomyModelProfile
from compass_agent.tools.builtin.retail.handler import RetailQueryResult, RetailRow
from compass_agent.tools.contracts import PhaseCanceled, StopRequested

from .test_agent_run import (
    CHAT,
    FakeModels,
    FakeRouting,
    binding,
    model_result,
    run_command,
    selected_route,
)
from .test_reliable_executor import executor
from .test_runtime import request

PERIOD = {"start": "2025-11-17", "end": "2025-11-24"}
COMPARE = {"start": "2025-11-24", "end": "2025-12-01"}


def profile(req, **changes):
    spec = req.access.spec
    return AutonomyModelProfile(
        provider_id=spec.provider_id,
        binding_version=spec.binding_version,
        sdk_model=spec.sdk_model,
        api_base=spec.api_base,
        input_tokens=100,
        output_tokens=2048,
        input_microusd=2,
        output_microusd=8,
    ).model_copy(update=changes)


def tool(name, call_id, **arguments):
    return ToolCall(
        id=call_id,
        function=ToolCallFunction(name=name, arguments=json.dumps(arguments)),
    )


def channel():
    return tool("retail_sales", "c", dimension="channel", period=PERIOD, compareTo=COMPARE)


def product():
    return tool(
        "retail_sales",
        "p",
        dimension="product",
        period=PERIOD,
        compareTo=COMPARE,
        channelCode="POS",
    )


def definition(*, select_todo=None):
    return tool(
        "todo_write",
        "plan",
        op="replace",
        baseVersion=0,
        selectTodoId=select_todo,
        items=[
            {
                "id": "t1",
                "goal": "channel_summary",
                "dependsOn": [],
                "optional": False,
                "period": PERIOD,
                "compareTo": COMPARE,
            },
            {
                "id": "t2",
                "goal": "product_breakdown",
                "dependsOn": ["t1"],
                "optional": False,
                "period": PERIOD,
                "compareTo": COMPARE,
                "channelFrom": "t1",
            },
        ],
    )


def select(todo, version=1):
    return tool("todo_write", f"pick-{todo}", op="select", baseVersion=version, todoId=todo)


def complete(todo, source, version=1):
    return tool(
        "todo_write",
        f"finish-{todo}",
        op="complete",
        baseVersion=version,
        todoId=todo,
        queryId=source,
    )


def output(*calls):
    return model_result(tool_calls=calls, token="fixture-token", finish="tool_calls")


def source(input_, call_id):
    return next(
        json.loads(message.content)["queryId"]
        for message in input_.messages
        if message.role == "tool"
        and message.tool_call_id == call_id
        and message.content
        and "queryId" in json.loads(message.content)
    )


class ScriptedModels(FakeModels):
    async def run(self, prepared, value, **kwargs):
        action = self.results.pop(0)
        ledger = kwargs["attempt_budget"]
        req = replace(request(), input=value)
        ledger.profiles = (profile(req),)
        req = replace(req, context=replace(req.context, call_id=prepared.call_id))
        assert ledger.reserve(req, prepared.call_id)
        ledger.settle(prepared.call_id, None)
        return action(value) if callable(action) else action


def submit(input_, *, planned=False, version=1):
    c, p = source(input_, "c"), source(input_, "p")
    claim = tool(
        "submit_analysis",
        "submit",
        kind="product_contribution",
        channelQueryId=c,
        productQueryId=p,
        channel={"code": "POS", "paidCent": "200", "comparePaidCent": "100", "deltaCent": "-100"},
        products=[
            {"code": "SPU-1", "paidCent": "200", "comparePaidCent": "100", "deltaCent": "-100"}
        ],
    )
    return output(complete("t2", p, version), claim) if planned else output(claim)


async def execute(
    actions,
    *,
    planned=False,
    limits=None,
    interrupt=False,
    vary_query=False,
    missing_product_once=False,
    route=None,
    autonomy=True,
    retail_bound=True,
    question=None,
):
    models = ScriptedModels(actions)
    events = []
    queried = []
    control = RunRegistry().register(OwnerKey.from_context(CHAT))

    async def query(prepared, _control):
        params = prepared.params
        assert params is not None
        queried.append(params.dimension)
        if interrupt:
            control.request_stop("user")
            await asyncio.sleep(0)
        first = 300 if vary_query and len(queried) > 1 else 200
        code, name = ("POS", "POS") if params.dimension == "channel" else ("SPU-1", "户外露营")
        return RetailQueryResult(
            "ok",
            params.dimension,
            params,
            (RetailRow(code, name, first, 100, 100 - first),),
            base_covered=True,
            comparison_covered=not (
                missing_product_once
                and params.dimension == "product"
                and queried.count("product") == 1
            ),
        )

    runner = RunService(
        cast(Any, models),
        cast(Any, FakeRouting(route or selected_route())),
        lambda _: binding() if retail_bound else None,
        retail_query=query,
        autonomy_profiles=() if autonomy else None,
        autonomy_limits=limits,
    )
    command = run_command()
    if question is not None or planned:
        command = command.model_copy(
            update={"question": question or "请先列计划：比较渠道并查商品"}
        )
    result = await runner.run(command, CHAT, control, events.append)
    extensions = [
        cast(dict[str, Any], event.payload.data)
        for event in events
        if isinstance(event, StreamExtension) and event.payload.name.startswith("compass.autonomy.")
    ]
    return result, queried, extensions


@pytest.mark.parametrize("planned", [False, True])
def test_run_reuses_same_entry_and_publishes_verified_answer(planned):
    def start(input_):
        system = input_.messages[0].content
        assert system and BUSINESS_PROMPT not in system
        if planned:
            assert '"end": "2025-12-01"' in system
        expected_tools = {
            "retail_sales",
            "todo_write",
            "submit_analysis",
        }
        if not planned:
            expected_tools.update(("database_query", "submit_database_result"))
        assert {item.function.name for item in input_.tools} == expected_tools
        return output(definition(select_todo="t1")) if planned else output(channel())

    def next_planned(input_):
        receipt = json.loads(input_.messages[-1].content)
        assert receipt["completeTodo"] == {
            "op": "complete",
            "baseVersion": 1,
            "todoId": "t1",
            "queryId": source(input_, "c"),
        }
        return output(tool("todo_write", "finish-t1", **receipt["completeTodo"], selectTodoId="t2"))

    if planned:
        actions = [
            start,
            output(channel()),
            next_planned,
            output(product()),
            lambda input_: output(complete("t2", source(input_, "p"))),
            submit,
        ]
    else:
        actions = [start, output(product()), submit]
    route = selected_route()
    route = (
        replace(
            route,
            intent=route.intent.model_copy(update={"scene_id": "SC-40"}),
            features=route.features.model_copy(update={"response_mode": "clarify"}),
            prompt=MODE_PROMPTS["clarify"],
        )
        if planned
        else replace(route, prompt=BUSINESS_PROMPT)
    )
    result, queried, events = asyncio.run(
        execute(
            actions, route=route, question=f"请先列计划：{RETAIL_PLAN_PRESET}" if planned else None
        )
    )
    assert result.status == "completed"
    assert "POS" in result.final_answer and "**户外露营**（SPU-1）" in result.final_answer
    assert result.file.status == "ready" and result.file.tool_call_id == "p"
    assert queried == ["channel", "product"]
    assert events[-1]["firstPlanStep"] == (1 if planned else None)
    assert events[-1]["budget"]["steps"]["used"] == (6 if planned else 3)
    if planned:
        assert events[0]["selectedTodoId"] == "t1"
        assert events[1]["selectedTodoId"] == "t1"
        assert events[2]["selectedTodoId"] == "t2"
        assert [item["status"] for item in events[-2]["items"]] == ["verified", "verified"]


@pytest.mark.parametrize(
    ("autonomy", "retail_bound", "reason"),
    [
        (False, True, "autonomy_disabled"),
        (True, False, "retail_connection_unavailable"),
    ],
)
def test_explicit_plan_stops_before_generation_when_prerequisites_are_missing(
    autonomy, retail_bound, reason
):
    result, queried, events = asyncio.run(
        execute([], planned=True, autonomy=autonomy, retail_bound=retail_bound)
    )
    assert result.status == "failed" and not queried
    assert events[-1]["reason"] == reason


def test_default_controlled_run_can_submit_on_round_twenty():
    def window(offset: int):
        start = date(2025, 11, 1) + timedelta(days=offset)
        return {"start": start.isoformat(), "end": (start + timedelta(days=1)).isoformat()}

    def final(input_):
        return output(
            tool(
                "submit_analysis",
                "publish",
                kind="channel_compare",
                channelQueryId=source(input_, "channel-18"),
                channel={
                    "code": "POS",
                    "paidCent": "200",
                    "comparePaidCent": "100",
                    "deltaCent": "-100",
                },
            )
        )

    actions = [
        output(
            tool(
                "retail_sales",
                f"channel-{index}",
                dimension="channel",
                period=window(index),
                compareTo=window(index + 1),
            )
        )
        for index in range(19)
    ]
    result, queried, events = asyncio.run(execute([*actions, final]))
    assert result.status == "completed" and len(queried) == 19
    assert events[-1]["budget"]["steps"] == {"limit": 20, "used": 20, "remaining": 0}


def test_plan_required_and_blocked_same_batch_before_sql():
    def correct(input_):
        previous = [json.loads(msg.content) for msg in input_.messages if msg.role == "tool"]
        assert [item["code"] for item in previous] == ["plan_required", "blocked_by_prior_action"]
        return output(definition(), select("t1"), channel())

    result, queried, events = asyncio.run(
        execute(
            [output(channel(), product()), correct, model_result(text="未经核对的 999 元")],
            planned=True,
        )
    )
    assert result.status == "failed" and queried == ["channel"]
    assert events[-1]["reason"] == "unverified_answer"
    assert len(events[-1]["partial"]) == 1


def test_preset_rejects_mismatched_dates_before_opening_the_retail_tool():
    items = json.loads(definition().function.arguments)["items"]
    items[0]["period"]["end"] = "2025-11-23"
    wrong = tool("todo_write", "wrong", op="replace", baseVersion=0, items=items)
    result, queried, events = asyncio.run(
        execute(
            [output(wrong, channel()), model_result(text="NEED_PERIOD")],
            question=f"请先列计划：{RETAIL_PLAN_PRESET}",
        )
    )
    assert result.status == "failed" and not queried
    assert [event["code"] for event in events[:-1]] == [
        "todo_preset_period_mismatch",
        "blocked_by_prior_action",
    ]


def test_mid_run_plan_preserves_evidence_and_rejects_invalid_changes():
    items = json.loads(definition().function.arguments)["items"]
    items.append({**items[0], "id": "t3", "optional": True})

    def adopt(input_):
        return output(
            tool("todo_write", "adopt", op="replace", baseVersion=0, items=items),
            select("t2"),
            product(),
        )

    def reject_change(input_):
        invalid = [*items[:2], {**items[2], "dependsOn": ["t3"]}]
        return output(
            complete("t1", source(input_, "c")),
            tool("todo_write", "revise", op="replace", baseVersion=1, items=invalid),
        )

    def proceed(input_):
        assert json.loads(input_.messages[-1].content)["code"] == "invalid_dependency"
        return output(
            select("t2"),
            product(),
            tool(
                "todo_write", "skip", op="skip", baseVersion=1, todoId="t3", reason="out_of_scope"
            ),
        )

    result, queried, events = asyncio.run(
        execute(
            [
                output(channel()),
                adopt,
                reject_change,
                proceed,
                lambda value: submit(value, planned=True),
            ],
            limits=AutonomyLimits(steps=5),
        )
    )
    assert result.status == "completed" and queried == ["channel", "product"]
    assert any(event.get("code") == "dependency_unmet" for event in events)
    assert events[-1]["firstPlanStep"] == 2 and events[-1]["planVersion"] == 1
    assert events[-2]["items"][2]["reason"] == "out_of_scope"


@pytest.mark.parametrize("scene_id", ["SC-02", "SC-33", "SC-36", "SC-37", "SC-39", "SC-40"])
def test_retail_is_available_across_scene_modes(scene_id):
    def start(input_):
        assert "retail_sales" in {item.function.name for item in input_.tools}
        return output(channel())

    intent = Intent(category_id=catalog()[1][scene_id]["category_id"], scene_id=scene_id)
    features = features_for(intent)
    route = replace(
        selected_route(),
        intent=intent,
        features=features,
        prompt=MODE_PROMPTS[features.response_mode],
        off_topic=scene_id == "SC-39",
    )
    result, queried, _events = asyncio.run(execute([start, output(product()), submit], route=route))
    assert result.status == "completed" and queried == ["channel", "product"]


@pytest.mark.parametrize("code", ["intent_invalid", "intent_unavailable"])
def test_routing_failure_keeps_its_stage_reason(monkeypatch, code):
    async def unavailable(*_args, **_kwargs):
        raise ModelError(code, 503)

    monkeypatch.setattr(FakeRouting, "select_route", unavailable)
    result, queried, events = asyncio.run(execute([]))
    assert result.status == "failed" and result.error_code == "model_failed"
    assert events[-1]["reason"] == code and not queried


def test_controlled_off_topic_chat_answers_without_querying_retail():
    def reply(input_):
        system = input_.messages[0].content
        assert system and "只输出 OUT_OF_SCOPE" in system and OFF_TOPIC_PROMPT not in system
        assert "retail_sales" in {item.function.name for item in input_.tools}
        return model_result(text="OUT_OF_SCOPE")

    route = selected_route()
    route = replace(
        route,
        intent=route.intent.model_copy(update={"scene_id": "SC-39"}),
        prompt=OFF_TOPIC_PROMPT,
        off_topic=True,
    )
    result, queried, _events = asyncio.run(execute([reply], route=route, question="你好，讲个笑话"))
    assert result.status == "completed" and "零售经营数据" in result.final_answer
    assert not queried


def test_missing_period_replans_without_requerying_verified_channel():
    def first_product(input_):
        return output(complete("t1", source(input_, "c")), select("t2"), product())

    def revise(input_):
        last = json.loads(input_.messages[-1].content)
        assert last["code"] == "missing_period_data"
        old = json.loads(definition().function.arguments)
        changed = old["items"][1]
        changed.pop("channelFrom")
        changed["channelCode"] = "POS"
        return output(
            tool("todo_write", "revise", op="replace", baseVersion=1, items=old["items"]),
            select("t2", 2),
            product(),
        )

    result, queried, events = asyncio.run(
        execute(
            [
                output(definition(), select("t1"), channel()),
                first_product,
                revise,
                lambda input_: submit(input_, planned=True, version=2),
            ],
            planned=True,
            missing_product_once=True,
        )
    )
    assert result.status == "completed"
    assert queried == ["channel", "product", "product"]
    assert events[-1]["planVersion"] == 2
    assert events[-1]["firstPlanStep"] == 1


def test_tool_budget_keeps_only_verified_partial_result():
    result, queried, events = asyncio.run(
        execute([output(channel()), output(product())], limits=AutonomyLimits(tools=1))
    )
    assert result.status == "failed" and queried == ["channel"]
    assert events[-1]["outcome"] == "budget_exhausted"
    assert events[-1]["reason"] == "max_tool_calls"
    assert events[-1]["partial"][0]["toolCallId"] == "c"


@pytest.mark.parametrize(
    ("actions", "limits", "reason", "expected_queries"),
    [
        ([output(channel())], AutonomyLimits(steps=1), "max_steps", []),
        ([output(channel())] * 3, None, "repeated_query", ["channel", "channel"]),
        ([output(tool("unsupported", "unknown"))] * 3, None, "consecutive_failures", []),
        (
            [
                output(definition(), select("t1")),
                output(select("t1")),
                output(select("t1")),
                output(select("t1")),
            ],
            None,
            "no_progress",
            [],
        ),
    ],
)
def test_stop_rules_prevent_further_dispatch(actions, limits, reason, expected_queries):
    result, queried, events = asyncio.run(execute(actions, limits=limits))
    assert result.status == "failed" and queried == expected_queries
    assert events[-1]["reason"] == reason


def test_conflicting_same_scope_stops_for_human_without_disputed_summary():
    result, queried, events = asyncio.run(
        execute([output(channel()), output(channel())], vary_query=True)
    )
    assert result.status == "failed" and queried == ["channel", "channel"]
    assert events[-1]["outcome"] == "human_required"
    assert events[-1]["reason"] == "evidence_conflict"
    assert not events[-1]["partial"]


@pytest.mark.parametrize(
    ("limits", "reason"),
    [
        (AutonomyLimits(tokens=150), "token_budget"),
        (AutonomyLimits(cost_microusd=450), "cost_budget"),
    ],
)
def test_reliable_executor_rechecks_budget_after_unknown_usage(limits, reason):
    async def scenario():
        req = request(5, max_tokens=10)
        budget = AutonomyBudget((profile(req),), limits)
        budget.generation = req.context.call_id
        sent = 0

        async def action(_req, session):
            nonlocal sent
            sent += 1
            session.resources.sent = True
            session.progress.usage = ModelUsage()
            raise RuntimeFailure("model_rate_limited", recovery="rejected_transient")

        result = await executor(action, jitter=lambda *_: 0).execute(
            req, LogicalPolicy(max_attempts=2), attempt_budget=budget
        )
        assert result.status == "failed" and sent == 1
        assert budget.reason == reason
        summary = budget.snapshot()
        assert summary.steps.used == 1 and summary.attempts == 1
        assert summary.tokens.used == 110 and summary.unknown_attempts == 1
        assert result.execution and len(result.execution.attempts) == 1

    asyncio.run(scenario())


def test_user_stop_during_short_phase_cleanup_preserves_receipt():
    async def scenario():
        control = RunRegistry().register(OwnerKey.from_context(CHAT))
        cleaning, release = asyncio.Event(), asyncio.Event()

        async def phase():
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cleaning.set()
                await release.wait()
                raise PhaseCanceled(cleanup_confirmed=True) from None

        task = asyncio.create_task(control.perform(phase, timeout_s=0.03))
        await asyncio.wait_for(cleaning.wait(), timeout=2)
        assert control.request_stop("user").status == "accepted"
        release.set()
        with pytest.raises(StopRequested):
            await task
        assert control.cleanup_confirmed and control.stop_reason == "user"

    asyncio.run(scenario())
