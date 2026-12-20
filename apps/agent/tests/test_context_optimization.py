"""跨轮选择、压缩、回填和重放。所有模型答复由本地测试给出。"""

import json
from dataclasses import replace
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from compass_agent.context_runtime.classifier import classification_history
from compass_agent.context_runtime.compaction import compact, measure, recent_turns
from compass_agent.context_runtime.contracts import DraftFrame
from compass_agent.context_runtime.history import TurnGroup, record_exchange
from compass_agent.context_runtime.model_step import call_model
from compass_agent.context_runtime.optimizer import Optimizer, describe
from compass_agent.context_runtime.selection import Selection
from compass_agent.harness.autonomy import AutonomyBudget, AutonomyLimits
from compass_agent.harness.context import ContextLimit
from compass_agent.harness.contracts import Step, ToolResult
from compass_agent.llm.continuation import canonical
from compass_agent.llm.contracts import AgentCallResponse
from compass_agent.promptops.reader import VersionedPrompt
from compass_agent.runtime.execution_trace import ExecutionTrace
from compass_agent.schemas import ChatMessage, GenerateInput, ModelTokenLimits
from compass_agent.settings import AutonomyModelProfile

from tests.test_tool_dispatcher import call
from tests.test_tool_results import store as store
from tests.test_tool_results import turn


@pytest.fixture
def anyio_backend():
    return "asyncio"


def history(n, size=32):
    return [
        TurnGroup(
            f"turn-{i:03d}",
            uuid4(),
            i,
            (
                ChatMessage(role="user", content=f"用户{i}" + ("x" * size)),
                ChatMessage(role="assistant", content=f"答复{i}"),
            ),
            (),
            (f"r{i}",),
        )
        for i in range(1, n + 1)
    ]


class Calls:
    def __init__(self, drop=(), limit=192 * 1024):
        self.drop = drop
        self.limit = limit
        self.batches = []
        self.summaries = []
        self.receipts = {}
        self.budget = None
        self.deadline = monotonic() + 90
        self.fail = False

    async def decision_config(self):
        return "选择规则", 1, self.limit

    async def decide(self, request, *_):
        self.batches.append(request)
        answers = {}
        for key in request.questions:
            p = 0.8 if key in self.drop else 0.79
            answers[key] = {
                "type": "choice",
                "choice": "drop",
                "probabilities": {"keep": 1 - p, "drop": p},
            }
        if self.fail:
            answers.popitem()
        return {"answers": answers, "attempt": str(uuid4())}

    async def summarize(self, request, *_):
        self.summaries.append(request)
        if self.fail:
            return {"reason": "timeout"}
        return {"text": "R-071 未入账 314.80 元，陈岚下个工作日核对", "attempt": str(uuid4())}


def optimizer(groups, calls):
    journal = SimpleNamespace(
        history_groups=groups, prior_actions=[], run_id=uuid4(), prompt=lambda _: "整理原文"
    )
    opt = Optimizer(journal, None, None, None, None, "继续退款")
    opt.calls = calls
    return opt


def draft(limit=12000):
    return DraftFrame(
        GenerateInput(
            messages=[
                ChatMessage(role="system", content="规则"),
                ChatMessage(role="user", content="继续退款"),
            ]
        ),
        1,
        0,
        0,
        limit,
    )


LIMITS = ModelTokenLimits(max_input_tokens=12032, max_output_tokens=512)


@pytest.mark.anyio
async def test_threshold_protection_reuse_and_topic_switch():
    calls = Calls({"turn-001", "turn-008"})
    short = optimizer(history(7), calls)
    await short.before_route()
    await short.optimize(draft(), None, LIMITS, None)
    assert not calls.batches
    groups = history(8)
    opt = optimizer(groups, calls)
    await opt.before_route()
    first = await opt.optimize(draft(), None, LIMITS, None)
    again = await opt.optimize(draft(), None, LIMITS, None)
    assert len(calls.batches) == 1 and first.request == again.request
    assert not calls.summaries
    assert [m.content for m in first.request.messages] == [
        "规则",
        *[m.content for g in groups[1:] for m in g.messages],
        "继续退款",
    ]
    assert first.receipt["selection"]["protected"] == ["turn-006", "turn-007", "turn-008"]
    assert "移出 1 轮" in (describe(first.receipt) or "")
    another = Selection(groups, "仓配进度", [])
    await another.advance(Calls())
    assert another.retained == groups


@pytest.mark.anyio
async def test_shared_context_early_stop_and_smaller_batches():
    groups = history(21)
    calls = Calls({"turn-001"})
    choice = Selection(groups, "继续退款", [])
    await choice.advance(calls)
    assert len(calls.batches) == 1 and len(calls.batches[0].questions) == 16
    assert choice.snapshot()["unjudged"] == ["turn-017", "turn-018"]
    assert groups[16] in choice.retained
    await choice.advance(calls, below=lambda _: False)
    a, b = calls.batches
    assert len(b.questions) == 2 and a.state == b.state
    assert len(a.state["candidates"]) == 18
    assert [g["groupId"] for g in a.state["candidates"]][16] == "turn-017"
    assert groups[1] in choice.retained and groups[16] in choice.retained
    # 用实际编码长度设定只能容纳四题的边界，所有候选背景仍完整保留。
    smaller = a.model_copy(update={"questions": dict(list(a.questions.items())[:4])})
    calls = Calls(limit=len(canonical(smaller.model_dump(mode="json"))) + 32)
    choice = Selection(groups, "继续退款", [])
    await choice.advance(calls, below=lambda _: True)
    assert [len(q.questions) for q in calls.batches] == [4]
    assert len(choice.retained) == 21
    assert calls.batches[0].state == a.state


@pytest.mark.anyio
async def test_skip_oversized_and_bad_responses_never_drop():
    groups = history(8)
    for calls in (Calls(limit=20), Calls({"turn-001"})):
        calls.fail = True
        choice = Selection(groups, "继续退款", [])
        await choice.advance(calls)
        assert choice.retained == groups and len(choice.snapshot()["unjudged"]) == 5
        assert len(calls.batches) == int(calls.limit > 20)


@pytest.mark.anyio
async def test_capacity_pruning_incremental_summary_and_tail():
    groups = history(6, 1800)
    calls = Calls({"turn-001"})
    opt = optimizer(groups, calls)
    result = await opt.optimize(draft(), None, LIMITS, None)
    assert len(calls.batches) == 1 and calls.summaries
    assert all(not r.stream and not r.tools and r.max_tokens == 512 for r in calls.summaries)
    assert all("turn-001" not in r.messages[1].content for r in calls.summaries)
    info = result.receipt
    assert info["summary"]["selectedGroupIds"] == [g.id for g in groups[1:]]
    assert info["tailGroupIds"] == ["turn-006"]
    assert "R-071" in (result.request.messages[1].content or "")
    assert (
        result.request.messages[0].content == "规则"
        and result.request.messages[-1].content == "继续退款"
    )
    assert measure(result.request) < 8400
    original = len(calls.summaries)
    await opt.optimize(draft(), None, LIMITS, None)
    assert len(calls.summaries) == original
    # 游标前重新保留的旧轮也要补进交接，移出曾经覆盖的轮则重新生成。
    params = dict(question="继续退款", policy="整理原文", limits=LIMITS, capacity=12000)
    complete = await compact(calls, groups, previous=info["summary"], **params)
    assert complete and json.loads(calls.summaries[-1].messages[-1].content)["previousSummary"]
    assert complete["coveredRanges"] == [f"r{i}" for i in range(1, 7)]
    prior = len(calls.summaries)
    await compact(calls, groups[1:], previous=complete, **params)
    assert not json.loads(calls.summaries[prior].messages[-1].content)["previousSummary"]


@pytest.mark.parametrize("n", [0, 3, 4])
def test_recent_whole_turns_only(n):
    groups = history(6, 100)
    budget = sum(
        len(canonical(m.model_dump(mode="json", exclude_none=True))) + 9
        for g in groups[6 - n :]
        for m in g.messages
    )
    assert recent_turns(groups, {g.id for g in groups}, budget) == groups[6 - n :]


@pytest.mark.anyio
async def test_chunk_long_unit_and_summary_failure():
    groups = history(1, 30000)
    calls = Calls()
    result = await optimizer(groups, calls).optimize(draft(), None, LIMITS, None)
    assert not result.receipt["tailGroupIds"] and len(calls.summaries) > 2
    assert all(measure(r) <= 12000 for r in calls.summaries)
    assert sum(r.messages[-1].content.count("x") for r in calls.summaries) == 30000
    calls.fail = True
    opt = optimizer(history(1, 9200), calls)
    result = await opt.optimize(draft(), None, LIMITS, None)
    assert result.receipt["summaryFailed"] and result.request.messages[1].content.startswith("用户")
    with pytest.raises(ContextLimit):
        await optimizer(groups, calls).optimize(draft(), None, LIMITS, None)


def exchange(content="{}"):
    tool = call("read_tool_result")
    return tool, [
        ChatMessage(role="assistant", tool_calls=[tool]),
        ChatMessage(role="tool", tool_call_id=tool.id, content=content),
    ]


@pytest.mark.anyio
async def test_authorized_original_history_includes_one_closed_batch_per_step(store):
    session = uuid4()
    with turn(store, session) as (_, journal):
        step = Step(uuid4(), 1, uuid4())
        await journal.call(
            "model",
            f"root/model:{step.id}",
            {"request": {"messages": []}},
            AsyncMock(return_value={"status": "completed"}),
            dict,
            yield_boundary=False,
        )
        tool, messages = exchange()
        step.tool_calls = (tool,)
        step.tool_results = [ToolResult(tool.id, "ok", "{}")]
        record_exchange(journal, step, messages)
        record_exchange(journal, step, messages)
    for i in range(2, 14):
        with turn(store, session, i):
            pass
    with turn(store, session, 14) as (ctx, journal):
        command = store.history_command(ctx.run_id, journal=journal)
        groups = journal.history_groups
        assert groups is not None and not command.history and len(groups) == 13
        assert len(classification_history(groups, "继续")) == 24
        assert list(groups[0].messages[1:-1]) == messages
        assert len(set(groups[0].ranges)) == 4
        assert len({g.run_id for g in groups}) == 13


@pytest.mark.anyio
async def test_real_model_frame_freezes_selection_and_replays_once(store, monkeypatch):
    def assets(tx, binding, paths):
        return [
            VersionedPrompt(
                p, 1, "a" * 64, '{"scenes":{}}' if p.endswith("scenes.json") else "规则"
            )
            for p in paths
        ]

    monkeypatch.setattr("compass_agent.context_runtime.pipeline.exact", assets)
    with turn(store, uuid4()) as (ctx, journal):
        journal.context_binding.update(scopeProfile="platform", policyVersion="context-v1")
        journal.context_phase = "query"
        journal.capabilities = AsyncMock(
            return_value={"analysis": True, "model": True, "plugins": False}
        )
        journal.history_groups = history(8)
        route = SimpleNamespace(
            provider_id=uuid4(),
            binding_version=1,
            limits=LIMITS,
            deliverable="business_qa",
            scene_id="SC-01",
            requires_plan=False,
        )
        live = AsyncMock(
            return_value=AgentCallResponse(
                kind="generate",
                call_id=uuid4(),
                provider_id=route.provider_id,
                config_version=1,
                status="completed",
                duration_ms=1,
                requested_model="mock",
                finish_reason="stop",
                text="已交接",
            )
        )
        executor = SimpleNamespace(
            models=SimpleNamespace(root_observation=None), _invoke_model_live=live
        )
        step = Step(uuid4(), 1, uuid4())
        trace = ExecutionTrace(lambda _: None)
        identifier = trace.start("model", "分析请求", stepId=str(step.id))
        trace.steps[str(step.id)] = identifier
        opt = Optimizer(journal, executor, ctx.trusted, ctx.control, None, "继续退款")
        journal.optimizer = opt
        calls = Calls({"turn-001"})
        monkeypatch.setattr(opt.calls, "decision_config", calls.decision_config)
        monkeypatch.setattr(opt.calls, "decide", calls.decide)
        await opt.before_route()
        for _ in range(2):
            await call_model(
                journal,
                executor,
                step,
                draft().request,
                route,
                ctx.trusted,
                ctx.control,
                None,
                trace.emit,
            )
        assert live.await_count == 1 and len(calls.batches) == 1
        assert step.prepared_request is not None
        texts = [m.content for m in step.prepared_request.messages]
        assert "答复1" not in texts and texts.count("答复8") == 1
        assert "移出 1 轮" in (trace.nodes[identifier].summary or "")


@pytest.mark.anyio
async def test_decision_timeout_and_budget_restored_without_redispatch(store, monkeypatch):
    with turn(store, uuid4()) as (ctx, journal):
        journal.capabilities = AsyncMock(return_value={"analysis": True, "model": True})
        journal.history_groups = history(8)
        monkeypatch.setattr(journal, "prompt", lambda _: "判断")
        provider = uuid4()
        profile = AutonomyModelProfile(
            provider_id=provider,
            kind="decision",
            sdk_model="jev",
            api_base="https://example.test",
            binding_version=1,
            input_tokens=6000,
            output_tokens=512,
            input_microusd=1,
            output_microusd=2,
        )

        async def timeout(prepared, request, *, attempt_budget, **kwargs):
            spec = SimpleNamespace(
                provider_id=provider,
                binding_version=1,
                sdk_model=None,
                api_model="jev",
                api_base=profile.api_base,
                adapter="systemone_decision",
            )
            physical = SimpleNamespace(
                input=request,
                access=SimpleNamespace(spec=spec, connection_params={}),
                context=SimpleNamespace(call_id=uuid4()),
            )
            attempt_id = uuid4()
            assert attempt_budget.reserve(physical, attempt_id)
            attempt_budget.settle(attempt_id, None)
            return SimpleNamespace(error_code="model_timeout", status="failed")

        models = SimpleNamespace(
            stage="analysis", prepare=AsyncMock(), run=AsyncMock(side_effect=timeout)
        )
        service = SimpleNamespace(
            models=models,
            routing=SimpleNamespace(provider=AsyncMock(return_value=(provider, "jev"))),
        )
        for _ in range(2):
            budget = AutonomyBudget((profile,), AutonomyLimits())
            opt = Optimizer(journal, service, ctx.trusted, ctx.control, budget, "继续")
            await opt.before_route()
            assert budget.unknown_attempts == 1 and budget.tokens == 6512 and budget.reason is None
            assert opt.selection.retained == journal.history_groups and len(opt.calls.receipts) == 1
            assert models.stage == "analysis"
        assert models.run.await_count == 1
        unavailable = AutonomyBudget((), AutonomyLimits())
        opt = Optimizer(journal, service, ctx.trusted, ctx.control, unavailable, "继续")
        await opt.before_route()
        assert opt.selection.reason == "unavailable" and models.run.await_count == 1
        unavailable.require_continue()


@pytest.mark.anyio
async def test_summary_rebuilds_continuation_without_losing_closed_batches():
    first = exchange("x" * 9000)[1]
    second = exchange("第二个结果")[1]
    last = exchange("第三个结果")[1]
    base = draft()
    calls = Calls()
    opt = optimizer([], calls)
    initial = base.request.model_copy(
        update={
            "messages": [
                *base.request.messages,
                *first,
                ChatMessage(role="user", content="仍需核对"),
                *second,
            ],
            "continuation_token": "original",
            "thinking": True,
        }
    )
    frame = await opt.optimize(replace(base, request=initial), None, LIMITS, None)
    assert not frame.request.thinking and frame.request.continuation_token is None
    assert frame.request.messages[-2:] == second
    assert frame.request.messages[-3].content == "仍需核对"
    assert len(frame.receipt["activeIds"]) == 1
    n = len(calls.summaries)
    # 模拟下一工具步和新的原生前缀。旧批已用摘要表示，只需继续交接第二批。
    next_request = frame.request.model_copy(
        update={
            "messages": [*frame.request.messages, *last],
            "continuation_token": "second",
            "thinking": True,
        }
    )
    after = await opt.optimize(
        replace(base, request=next_request), None, LIMITS, {"optimization": frame.receipt}
    )
    assert after.request.messages[-2:] == last
    assert not after.request.thinking and not after.request.continuation_token
    assert len(after.receipt["activeIds"]) == 2
    assert after.receipt["activeIds"][:1] == frame.receipt["activeIds"]
    assert len(calls.summaries) == n + 1
    delta = json.loads(calls.summaries[-1].messages[-1].content)
    assert delta["previousSummary"] and len(delta["groups"]) == 1
    assert delta["groups"][0]["messages"][-1]["content"] == "第二个结果"


@pytest.mark.anyio
async def test_watermark_exact_boundary_and_unjudged_critical_fact():
    groups = history(5, 1000)
    calls = Calls(limit=1)
    opt = optimizer(groups, calls)
    base = draft()
    raw = await opt.optimize(base, None, LIMITS, None)
    pad = 8400 - measure(raw.request)
    assert pad > 0
    await opt.optimize(replace(base, extra_bytes=pad - 1), None, LIMITS, None)
    assert not calls.summaries
    at = await opt.optimize(replace(base, extra_bytes=pad), None, LIMITS, None)
    assert at.receipt["measuredUsage"]["before"] == 8400
    assert not calls.batches and len(calls.summaries) == 1
    assert at.receipt["selection"]["unjudged"] == ["turn-001", "turn-002"]
    assert "用户2" in calls.summaries[0].messages[-1].content


@pytest.mark.anyio
async def test_frozen_background_on_takeover_and_changed_sources():
    from compass_agent.models.errors import ModelError

    groups = history(21)
    calls = Calls()
    initial = Selection(groups, "核对", [])
    await initial.advance(calls, below=lambda _: True, observations=["第 17 轮引用第 2 轮"])
    resume = Selection(groups, "核对", [])
    resume.restore(initial.snapshot())
    await resume.advance(calls, below=lambda _: False, observations=["另一次调用"])
    assert len(calls.batches) == 2 and calls.batches[0].state == calls.batches[1].state
    assert list(calls.batches[-1].questions) == ["turn-017", "turn-018"]
    changed = Selection(
        [replace(groups[0], source_deps=({"revision": 2},)), *groups[1:]], "核对", []
    )
    with pytest.raises(ModelError, match="context_access_changed"):
        changed.restore(initial.snapshot())


@pytest.mark.anyio
@pytest.mark.parametrize("amount", ["314.80", "327.15"])
async def test_summary_call_uses_current_evidence_and_replays_usage(store, monkeypatch, amount):
    from compass_agent.schemas import ModelUsage

    with turn(store, uuid4()) as (ctx, journal):
        journal.capabilities = AsyncMock(return_value={"analysis": True, "model": True})
        journal.history_groups = history(1, 9000)
        group = journal.history_groups[0]
        fact = f"R-071 退款 {amount} 元尚未入账，陈岚下个工作日核对"
        journal.history_groups = [
            replace(
                group, messages=(*group.messages[:-1], ChatMessage(role="assistant", content=fact))
            )
        ]
        monkeypatch.setattr(journal, "prompt", lambda _: "交接")
        provider = uuid4()
        route = SimpleNamespace(provider_id=provider, binding_version=1)

        async def summarize(prepared, request, **kwargs):
            assert not request.tools and not request.stream and not request.thinking
            assert request.max_tokens == 512
            # 受控替身从本次材料提取交接事实，避免硬编码答案掩盖金额或状态串用。
            material = json.loads(request.messages[-1].content)
            # 512 Token 的摘要预算触发按消息分段。只有拿到最后一段才能提取实际金额。
            assert measure(request) <= 512 * 12
            text = "退款资料待核对"
            for part in material["groups"]:
                for msg in part.get("messages", part.get("batch", [])):
                    if msg["role"] == "assistant":
                        text = msg["content"]
            return AgentCallResponse(
                kind="generate",
                call_id=uuid4(),
                provider_id=provider,
                config_version=1,
                status="completed",
                duration_ms=3,
                requested_model="mock",
                finish_reason="stop",
                text=text,
                usage=ModelUsage(input_tokens=1400, output_tokens=32),
            )

        models = SimpleNamespace(
            stage="analysis", prepare=AsyncMock(), run=AsyncMock(side_effect=summarize)
        )
        service = SimpleNamespace(models=models)
        for _ in range(2):
            opt = Optimizer(journal, service, ctx.trusted, ctx.control, None, "继续退款")
            frame = await opt.optimize(draft(), route, LIMITS, None)
            assert frame.receipt["summary"]["text"] == fact
            assert fact in (frame.request.messages[1].content or "")
            receipt = next(iter(frame.receipt["attemptRefs"].values()))
            assert receipt["providerUsage"]["input_tokens"] == 1400
            # 第二次装配必须完全使用 Journal，不能重复计费。
            assert models.run.await_count == len(frame.receipt["summary"]["attemptRefs"]) > 1


def test_pruning_is_private_and_preserves_error_and_ref():
    from compass_agent.context_runtime.compaction import prune

    payload = {
        "ref": "original",
        "format": "table",
        "preview": ["x" * 800],
        "status": "ok",
        "returnedRows": 8000,
    }
    message = exchange(json.dumps(payload))[1][-1]
    result = prune(message)["content"]
    assert (
        result["previewOmitted"] and result["ref"] == "original" and result["returnedRows"] == 8000
    )
    assert json.loads(message.content or "") == payload
    failure = exchange('{"code":"denied"}')[1][-1]
    assert prune(failure)["content"] == failure.content
