"""L25 使用真实的私有存储、租约和子进程，模型由本地固定响应代替。"""

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from compass_agent.goal import anchor, controller, handoff, ledger, service
from compass_agent.goal.contracts import GOAL_INPUT, ChildReturn, DelegationTask
from compass_agent.harness.autonomy import AutonomyBudget, AutonomyLimits
from compass_agent.runtime.entities import AgentGoal
from compass_agent.runtime.store import now
from compass_agent.runtime.subagent import SubAgent
from compass_agent.schemas import GoalResponse
from compass_agent.tools.builtin.sub_agent import SubAgentInput
from compass_agent.tools.contracts import ToolRejected
from pydantic import ValidationError

from tests.test_tool_dispatcher import context
from tests.test_tool_results import store as store
from tests.test_tool_results import turn

PROPOSE = {
    "op": "propose",
    "contract": {
        "objective": "月度分析",
        "acceptance": [{"id": "a1", "text": "销售"}, {"id": "a2", "text": "营销"}],
        "constraints": ["只看华东"],
    },
    "budget": {"maxRounds": 3},
}


def bind(store, ctx, journal):
    req = GOAL_INPUT.validate_python(PROPOSE)
    assert req.op == "propose"
    with store.transaction() as tx:
        session, run = store.lock(tx, ctx.run_id)
        goal = AgentGoal(
            id=uuid4(),
            session_id=session.id,
            created_at=now(),
            updated_at=now(),
            status="active",
            last_settled_ordinal=0,
            contract=req.contract.model_dump(mode="json"),
            budget=req.budget.model_dump(mode="json", by_alias=True),
        )
        tx.add(goal)
        tx.flush()
        run.config_snapshot = {**run.config_snapshot, "goal": controller.binding(goal)}
    journal.goal_bound = True
    return goal.id


def operation(ctx, journal, call_id, **data):
    return service.apply(
        journal, replace(ctx, call_id=call_id), GOAL_INPUT.validate_python(data), None
    )


@pytest.mark.anyio
@pytest.mark.parametrize("reason", ["revoked", "narrowed", "transient"])
async def test_inaccessible_effect_is_not_dispatched_again(store, monkeypatch, reason):
    from compass_agent.goal import evidence
    from compass_agent.tools.contracts import AuthorizedInput

    with turn(store, uuid4()) as (ctx, journal):
        bind(store, ctx, journal)
        ctx = replace(ctx, call_id="chart")
        ctx.sources["input"] = AuthorizedInput(ctx.run_id, ctx.owner, {"rows": [[18]]})
        tool = SimpleNamespace(
            tool=SimpleNamespace(name="python_analysis"),
            args={"source_query_id": "input", "code": "draw(data)"},
        )
        key = evidence.fingerprint(tool.tool.name, tool.args, ctx)
        source = {"kind": "metadata", "connection": "report"}
        if reason == "transient":
            source = {"kind": "transient", "epoch": str(uuid4())}
        assert ledger.remember(
            journal, ctx, key, {"sourceRefs": [source], "result": {"artifacts": ["private"]}}
        )
        monkeypatch.setattr(ledger.source_access, "allows", lambda *_a, **_kw: reason != "revoked")
        if reason == "narrowed":
            ctx = replace(ctx, allowed_connections=frozenset())

        async def forbidden(*_):
            pytest.fail("已完成的写入在无法复核来源时被再次执行")

        # 无权取得旧产物时，拒绝返回结果，也不能把它当成从未执行过的调用。
        with pytest.raises(ToolRejected, match="goal_effect_unavailable"):
            await evidence.invoke_with_evidence(tool, ctx, forbidden)


@pytest.mark.anyio
async def test_gate_remedies_and_replay(store):
    sid = uuid4()
    with turn(store, sid) as (ctx, journal):
        with pytest.raises(ToolRejected, match="goal_confirmation_required"):
            operation(ctx, journal, "unauthorized", **PROPOSE)
        assert service.view(store, sid, ctx.trusted)["goal"] is None
        bind(store, ctx, journal)
        todo = {"key": "marketing", "title": "核对投放", "type": "todo"}
        failure = {"key": "failed", "title": "已排除旧口径", "type": "failure"}
        first = operation(ctx, journal, "r1", op="record", items=[todo, failure])
        assert operation(ctx, journal, "r1", op="record", items=[todo, failure]) == first
        visible = GoalResponse.model_validate(service.view(store, sid, ctx.trusted))
        assert visible.goal and visible.goal.todos == ["核对投放"]
        saved = ledger.remember(
            journal,
            ctx,
            "query:sales",
            {
                "sourceRefs": [{"kind": "transient", "epoch": str(journal.epoch)}],
                "title": "销售查询",
                "result": {"total": 18},
            },
        )
        assert saved
        evidence, _ = saved
        sale = {
            "type": "conclusion",
            "key": "sales",
            "title": "销售合计",
            "factKey": "total",
            "value": "18",
            "acceptanceIds": ["a1"],
            "evidenceIds": [evidence],
        }
        with pytest.raises(ToolRejected, match="goal_evidence_forbidden"):
            operation(
                ctx, journal, "bad", op="record", items=[{**sale, "evidenceIds": ["foreign"]}]
            )
        operation(ctx, journal, "r2", op="record", items=[sale])
        denied = operation(ctx, journal, "try", op="complete", expectedRevision=1)
        assert not denied["accepted"] and set(denied["gaps"]) == {"a2", "marketing"}
        for _ in range(2):
            prefix = anchor.assemble(journal, ctx.trusted, None)
            assert prefix
            assert all(
                s in prefix
                for s in ["月度分析", "只看华东", "已排除旧口径", "核对投放", "补充验收证据", "18"]
            )
        operation(
            ctx,
            journal,
            "r3",
            op="record",
            items=[
                {**sale, "key": "campaign", "title": "营销核验", "acceptanceIds": ["a2"]},
                {**todo, "type": "todo_done"},
                {**todo, "type": "todo_done", "key": "remedy:a2"},
            ],
        )
        assert operation(ctx, journal, "done", op="complete", expectedRevision=1)["accepted"]


@pytest.mark.anyio
async def test_anchor_keeps_earliest_required_work_and_failures_when_ledger_grows(store):
    with turn(store, uuid4()) as (ctx, journal):
        bind(store, ctx, journal)
        items = [
            {"type": kind, "title": f"{kind}-{i}", "key": f"{kind}.{i}"}
            for kind, count in (("todo", 30), ("failure", 11))
            for i in range(count)
        ]
        for offset in range(0, len(items), 10):
            operation(
                ctx, journal, f"batch{offset}", op="record", items=items[offset : offset + 10]
            )
        # 验收打回还会增加系统待办，不能让它挤掉最早的人工待办。
        operation(ctx, journal, "check", op="complete", expectedRevision=1)
        prefix = anchor.assemble(journal, ctx.trusted, None)
        assert prefix and all(f"[{item['key']}]" in prefix for item in items)
        assert "[remedy:a1]" in prefix and "[remedy:a2]" in prefix


@pytest.mark.anyio
async def test_child_merge_filters_foreign_ids_and_keeps_both_conflicting_facts(store):
    with turn(store, uuid4()) as (ctx, journal):
        bind(store, ctx, journal)
        for value in [12, 17]:
            child = handoff.ChildSession(str(uuid4()), "复核", 3)
            key = "query:" + str(value)
            saved = ledger.remember(journal, ctx, key, {"title": key, "sourceRefs": []})
            assert saved
            eid, _ = saved
            child.evidence.add(eid)
            child.returned = ChildReturn.model_validate(
                {
                    "status": "completed",
                    "summary": "检查完成",
                    "findings": [
                        {
                            "statement": "库存",
                            "factKey": "stock",
                            "value": value,
                            "evidenceIds": [eid, "other"],
                        }
                    ],
                }
            )
            delivery = handoff.delivery(child, "库存", "returned")
            assert delivery["rejectedEvidenceIds"] == ["other"]
            assert delivery["result"]["findings"][0]["evidenceIds"] == [eid]
            for _ in range(2):
                handoff.merge(journal, ctx, child, delivery)
        with store.transaction() as tx:
            session, run = store.lock(tx, ctx.run_id)
            entries = ledger.read(store, tx, ledger.resolve(tx, run))
            assert len(entries) == 6
            assert {e.body["value"] for e in entries.values() if e.row.status == "conflict"} == {
                "12",
                "17",
            }


@pytest.mark.anyio
async def test_delegation_contract_rejects_invalid_scope():
    ctx = context("database_query")
    with pytest.raises(ValidationError):
        SubAgentInput.model_validate({"prompt": "x", "tasks": [{"name": "x", "objective": "x"}]})
    with pytest.raises(ToolRejected, match="delegation_out_of_scope"):
        handoff.packages(
            None, ctx, [DelegationTask(name="越权", objective="写入", tools=["python_analysis"])]
        )
    with pytest.raises(ToolRejected, match="delegation_input_forbidden"):
        handoff.packages(
            None,
            ctx,
            [
                DelegationTask.model_validate(
                    {
                        "name": "库存",
                        "objective": "核对",
                        "inputs": [{"kind": "ledger", "id": "foreign"}],
                    }
                )
            ],
        )


@pytest.mark.anyio
async def test_concurrent_children_have_private_budgets_and_ordered_delivery(monkeypatch):
    ctx = context("database_query")
    tasks = [
        DelegationTask(name="库存", objective="分析库存", tools=[]),
        DelegationTask(name="转化", objective="分析转化"),
        DelegationTask(name="营销", objective="分析营销", tools=["database_query"]),
    ]
    parent = AutonomyBudget((), AutonomyLimits())
    agent = SubAgent(SimpleNamespace(budget=parent, state=SimpleNamespace(trace=None)))
    overlap = asyncio.Event()
    running = set()

    async def process(prompt, scoped, node, child):
        assert json.loads(prompt)["objective"] == "分析" + child.name
        assert scoped.budget is not parent
        assert scoped.visible_names == (set() if child.name == "库存" else {"database_query"})
        running.add(scoped.call_id)
        assert len(running) <= 2
        if len(running) == 2:
            overlap.set()
        await asyncio.wait_for(overlap.wait(), timeout=2)
        running.remove(scoped.call_id)
        return child.name

    monkeypatch.setattr(agent, "_process", process)
    deliveries = (await agent.delegate(tasks, ctx, None))["deliveries"]
    assert [d["answer"] for d in deliveries] == [t.name for t in tasks]
    assert all(d["status"] == "partial" for d in deliveries)
    assert not parent.children and len({d["childRunId"] for d in deliveries}) == 3
    agent.bindings.budget = AutonomyBudget((), AutonomyLimits(steps=6))
    with pytest.raises(ToolRejected, match="delegation_budget_exceeded"):
        await agent.delegate(tasks, ctx, None)


@pytest.mark.anyio
async def test_structured_reports_are_child_only_and_parent_answers_last():
    from tests.test_dynamic_workflow import (
        FakeModels,
        MemoryAssets,
        WorkflowDrafts,
        model_result,
        response,
        run,
    )

    class Models(FakeModels):
        async def run(self, prepared, request, **kwargs):
            if not any(t.function.name == "report_to_parent" for t in request.tools):
                return await super().run(prepared, request, **kwargs)
            assert {t.function.name for t in request.tools} == {
                "database_query",
                "report_to_parent",
            }
            assert "父任务私有信息" not in str(request.messages)
            name = json.loads(request.messages[1].content)["name"]
            if len(request.messages) == 2:
                return response(
                    "report_to_parent", {"kind": "progress", "summary": name + "检查中"}
                )
            return response(
                "report_to_parent",
                {"kind": "final", "result": {"status": "completed", "summary": name + "完成"}},
                identifier="end",
            )

    tasks = [{"name": n, "objective": n + "分析"} for n in ("库存", "转化")]
    models = Models([response("sub_agent", {"tasks": tasks}), model_result(text="综合结论")])
    result, _ = await run(models, MemoryAssets(), WorkflowDrafts(), question="父任务私有信息")
    assert result.status == "completed" and result.final_answer == "综合结论"
    data = json.loads(models.requests[-1][1].messages[-1].content)
    assert [d["answer"] for d in data["deliveries"]] == ["库存完成", "转化完成"]
    assert all(d["reason"] == "returned" for d in data["deliveries"])


def test_subtree_excludes_siblings_and_uses_latest_revision():
    from compass_agent.api.goals import subtree
    from compass_agent.models.errors import ModelError
    from compass_agent.schemas import RunExecutionNode

    rid, cid, other, root_id, child_id, peer_id = [str(uuid4()) for _ in range(6)]

    def packet(identifier, parent=None, child=None, revision=1):
        node = RunExecutionNode.model_validate(
            {
                "id": identifier,
                "parentId": parent,
                "revision": revision,
                "kind": "subagent" if child else "tool",
                "title": "核对",
                "startedAtMs": 1 if not parent else 2,
                "status": "running",
                "subagent": {"name": "库存", "childRunId": child} if child else None,
            }
        )
        value = SimpleNamespace(kind="execution.node", value=node)
        return SimpleNamespace(run_id=rid, event=SimpleNamespace(type="view.upsert", payload=value))

    snapshot = SimpleNamespace(
        cursors=[SimpleNamespace(run_id=rid, seq="30-0")],
        packets=[
            packet(peer_id, child=other),
            packet(child_id, root_id, revision=2),
            packet(root_id, child=cid),
            packet(child_id, root_id),
            packet(str(uuid4()), peer_id),
        ],
    )
    result = subtree(snapshot, rid, cid)
    assert result.seq == "30-0" and [(n.id, n.revision) for n in result.nodes] == [
        (root_id, 1),
        (child_id, 2),
    ]
    for foreign in [(rid, str(uuid4())), (str(uuid4()), cid)]:
        with pytest.raises(ModelError, match="not_found"):
            subtree(snapshot, *foreign)


@pytest.mark.parametrize(("limit", "reason"), [(3, "budget_exhausted"), (8, "no_progress")])
def test_goal_settles_once_and_stops_after_three_rounds(limit, reason, monkeypatch):
    gid = uuid4()
    goal = SimpleNamespace(
        id=gid,
        revision=1,
        status="active",
        runtime_state={},
        last_settled_ordinal=0,
        rounds_started=0,
        tokens_used=0,
        cost_used_microusd=0,
        ledger_revision=1,
        budget={"maxRounds": limit, "tokens": 10000, "costMicrousd": 2000},
    )
    monkeypatch.setattr(controller, "usage", lambda *_: (90, 33))
    for number in range(1, 4):
        run = SimpleNamespace(
            id=uuid4(),
            status="completed",
            ordinal=number,
            reason_code=None,
            config_snapshot={"goal": controller.binding(goal, number)},
        )
        goal.rounds_started = number
        controller.settle(None, goal, run)
        controller.settle(None, goal, run)
    assert goal.tokens_used == 270 and goal.cost_used_microusd == 99
    assert goal.reason_code == reason and goal.status != "active"


@pytest.mark.anyio
async def test_truncated_summary_retries_twice_and_keeps_previous_snapshot():
    from compass_agent.context_runtime.compaction import compact

    from tests.test_context_optimization import LIMITS, history

    sizes = []

    class Truncated:
        async def summarize(self, request, key):
            sizes.append(len(request.messages[-1].content))
            return {"reason": "truncated"}

    previous = {"text": "之前的完整交接"}
    result = await compact(
        Truncated(),
        history(1, 9000),
        question="核对",
        policy="交接",
        limits=LIMITS,
        capacity=12000,
        previous=previous,
    )
    assert result is None and previous == {"text": "之前的完整交接"}
    assert len(sizes) == 3 and sizes[0] > sizes[1] > sizes[2]


@pytest.mark.anyio
async def test_delegation_cannot_expand_parent_database_bindings(store, monkeypatch):
    from compass_agent.context_runtime import pipeline

    permitted, hidden = str(uuid4()), str(uuid4())
    monkeypatch.setattr(pipeline, "sources", lambda *_: {permitted: 1, hidden: 1})
    with turn(store, uuid4()) as (ctx, journal):
        ctx = replace(ctx, call_id="scope", allowed_connections=frozenset({permitted}))
        task = DelegationTask.model_validate(
            {"name": "库存", "objective": "检查库存", "connectionIds": [hidden]}
        )
        with pytest.raises(ToolRejected, match="delegation_out_of_scope"):
            handoff.packages(journal, ctx, [task])
        implicit = DelegationTask(name="库存", objective="检查库存")
        package, bindings = handoff.packages(journal, ctx, [implicit])[0]
        assert bindings == {permitted} and hidden not in json.dumps(package)
        restricted = task.model_copy(update={"connection_ids": []})
        _, bindings = handoff.packages(
            journal, replace(ctx, call_id="no-connections"), [restricted]
        )[0]
        assert bindings == frozenset()
