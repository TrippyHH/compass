"""在独立 PostgreSQL 数据库核对并发补轮与插话的事务边界。"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from compass_agent.goal import controller, service
from compass_agent.runtime.entities import AgentRun
from compass_agent.runtime.store import RuntimeStore
from compass_agent.schemas import GoalAction
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select

from tests.test_database_tools_integration import db
from tests.test_database_tools_integration import targets as targets
from tests.test_goal import bind, operation
from tests.test_tool_results import turn


@pytest.fixture
def pg(targets):
    url, _ = targets("goal")
    db.migrate()
    engine = create_engine(url)
    try:
        store = RuntimeStore(engine, Fernet.generate_key().decode())
        store.context_enabled = False
        store.ready = True
        yield store
    finally:
        engine.dispose()


def publish_pending(pg, rid):
    """模拟流分配序号，沿用真实投影与投递确认，避免控制器越过待发事件。"""
    entries = []
    for box in pg.pending(rid):
        packets = box.payload["packets"]
        for i, packet in enumerate(packets):
            entries.append(
                (
                    f"{len(entries) + 1}-0",
                    {
                        "packet": packet,
                        "outboxId": str(box.id),
                        "batchIndex": i,
                        "batchSize": len(packets),
                    },
                )
            )
    pg.project(rid, entries)
    assert not pg.pending(rid)


@pytest.mark.anyio
@pytest.mark.parametrize("action", ["pause", "interrupt"])
async def test_single_auto_round_and_queued_interrupt(pg, action):
    from compass_agent.models.errors import ModelError

    sid = uuid4()
    with turn(pg, sid) as (ctx, journal):
        gid = bind(pg, ctx, journal)
        operation(
            ctx,
            journal,
            "first",
            op="record",
            items=[{"key": "check", "type": "todo", "title": "营销分析"}],
        )
        controller.tick(pg)
        assert not service.view(pg, sid, ctx.trusted)["automatic"]
    # 两个消费者并发扫描也只能提交一轮。
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: controller.process(pg, sid, gid), range(2)))
    controller.tick(pg)
    with pg.transaction() as tx:
        runs = tx.scalars(select(AgentRun).order_by(AgentRun.ordinal)).all()
        assert len(runs) == 2 and runs[-1].config_snapshot["goal"]["round"] == 1
    command = GoalAction.model_validate(
        {"action": action, "requestId": uuid4(), "expectedRevision": 1}
    )
    receipt = controller.act(pg, ctx.trusted, sid, command)
    assert (
        receipt["control"] == "cancel" and controller.act(pg, ctx.trusted, sid, command) == receipt
    )
    view = service.view(pg, sid, ctx.trusted)["goal"]
    assert view["status"] == "paused" and view["usage"]["rounds"] == 0
    assert view["todos"] == ["营销分析"]
    canceled_id = runs[-1].id
    publish_pending(pg, canceled_id)
    controller.tick(pg)
    assert not service.view(pg, sid, ctx.trusted)["automatic"]
    with pytest.raises(ModelError, match="goal_stale_revision"):
        controller.act(pg, ctx.trusted, sid, command.model_copy(update={"request_id": uuid4()}))
    if action == "pause":
        # 主动暂停必须由本人明确恢复，不能靠下一次调度扫描自动继续。
        controller.act(
            pg,
            ctx.trusted,
            sid,
            GoalAction.model_validate(
                {"action": "resume", "requestId": uuid4(), "expectedRevision": 2}
            ),
        )
    else:
        # 用户插话结束后重排同一轮，不能命中此前已经取消的请求。
        with turn(pg, sid, 3) as (ctx, journal):
            with pg.transaction() as tx:
                _, user_run = pg.lock(tx, ctx.run_id)
                config = dict(user_run.config_snapshot)
                controller.bind_goal(tx, sid, config, None)
                user_run.config_snapshot = config
    controller.tick(pg)
    with pg.transaction() as tx:
        new_run = controller.latest(tx, sid)
        assert new_run.id != canceled_id and new_run.ordinal == (4 if action == "interrupt" else 3)
        assert new_run.config_snapshot["goal"]["round"] == 1


@pytest.mark.anyio
@pytest.mark.parametrize("previous_action", [None, "pause", "interrupt"])
async def test_propose_requires_owner_and_replays_single_approval(pg, previous_action):
    from tests.test_goal import PROPOSE

    sid = uuid4()
    draft = PROPOSE
    ordinal = 1
    if previous_action:
        with turn(pg, sid) as (ctx, journal):
            gid = bind(pg, ctx, journal)
        ordinal += 1
        in_flight = None
        if previous_action == "interrupt":
            # 真正领取前两轮，在第二轮仍持有租约时发送插话。
            controller.tick(pg)
            with pg.transaction() as tx:
                first_id = controller.latest(tx, sid).id
            epoch = pg.claim(first_id, uuid4())
            pg.finish(first_id, epoch, "completed", answer="销售已完成")
            publish_pending(pg, first_id)
            controller.tick(pg)
            with pg.transaction() as tx:
                second_id = controller.latest(tx, sid).id
            in_flight = (second_id, pg.claim(second_id, uuid4()))
            ordinal += 2
        command = GoalAction.model_validate(
            {"action": previous_action, "requestId": uuid4(), "expectedRevision": 1}
        )
        receipt = controller.act(pg, ctx.trusted, sid, command)
        if in_flight:
            second_id, second_epoch = in_flight
            assert receipt["control"] == "cancel" and receipt["runId"] == str(second_id)
            pg.finish(second_id, second_epoch, "completed")
            assert pg.read_run(second_id).status == "canceled"
            publish_pending(pg, second_id)
            controller.tick(pg)
            assert service.view(pg, sid, ctx.trusted)["goal"]["usage"]["rounds"] == 2
        draft = {
            **PROPOSE,
            "goalId": str(gid),
            "expectedRevision": 2,
            "contract": {**PROPOSE["contract"], "objective": "限定华东销售分析"},
        }
    ctx = await approve_goal(pg, sid, ordinal, draft)

    # 同一份审批既不重复更新，也不能替用户恢复手动暂停的目标。
    controller.tick(pg)
    state = service.view(pg, sid, ctx.trusted)
    if previous_action == "pause":
        assert state["goal"]["status"] == "paused"
        assert state["goal"]["reasonCode"] == "user_paused"
        assert not state["automatic"]
        resume = GoalAction.model_validate(
            {"action": "resume", "requestId": uuid4(), "expectedRevision": 3}
        )
        controller.act(pg, ctx.trusted, sid, resume)
        controller.tick(pg)
        state = service.view(pg, sid, ctx.trusted)
    assert state["automatic"] and state["goal"]["status"] == "active"
    with pg.transaction() as tx:
        auto = controller.latest(tx, sid)
        assert auto.config_snapshot["goal"]["revision"] == state["goal"]["revision"]
    if previous_action == "interrupt":
        assert auto.config_snapshot["goal"]["round"] == 3
        epoch = pg.claim(auto.id, uuid4())
        pg.finish(auto.id, epoch, "completed", answer="已核对华东销售，营销待补查")
        publish_pending(pg, auto.id)
        controller.tick(pg)
        controller.tick(pg)
        stopped = service.view(pg, sid, ctx.trusted)
        assert stopped["goal"]["status"] == "budget_limited"
        assert stopped["goal"]["usage"]["rounds"] == 3
        assert not stopped["automatic"] and stopped["runId"] == str(auto.id)


@pytest.mark.anyio
async def test_reuse_reissues_evidence_and_drops_revoked_inputs(pg, monkeypatch, tmp_path):
    from dataclasses import replace
    from hashlib import sha256
    from types import SimpleNamespace

    from compass_agent.context_runtime import source_access
    from compass_agent.goal import anchor, evidence, ledger, resume
    from compass_agent.tools.contracts import (
        ArtifactRef,
        AuthorizedInput,
        ExecutionReceipt,
        ToolExecutionResult,
    )

    sid = uuid4()
    revisions = {"sales": 1, "stock": 1, "report": 1}

    # 在真实库里保存密文，模拟上游权限服务撤销库存、更新销售连接版本。
    def allows(_store, _context, refs, **kwargs):
        return all(revisions.get(r["connection"]) == r["revision"] for r in refs)

    monkeypatch.setattr(source_access, "allows", allows)
    monkeypatch.setattr(evidence, "allows", allows)
    monkeypatch.setattr(resume, "sources", lambda *_: revisions)
    physical = []
    prepared = SimpleNamespace(
        tool=SimpleNamespace(name="database_query"),
        args={"op": "query", "sql": "SELECT 18 AS total"},
    )

    async def query(args, ctx):
        physical.append(ctx.run_id)
        return ExecutionReceipt(
            ctx.call_id,
            "ok",
            "confirmed",
            {"rows": [[18]], "resultId": str(uuid4())},
            source_deps=(
                {"kind": "retail", "connection": "sales", "revision": revisions["sales"]},
            ),
        )

    def pause_and_resume(ctx):
        for action in ("pause", "resume"):
            revision = service.view(pg, sid, ctx.trusted)["goal"]["revision"]
            command = GoalAction.model_validate(
                {"action": action, "requestId": uuid4(), "expectedRevision": revision}
            )
            controller.act(pg, ctx.trusted, sid, command)

    report_path = tmp_path / "monthly.csv"
    report_id = str(uuid4())
    report_bytes = b"total\n18\n"

    async def report(ctx):
        # 模拟沙箱返回已接收文件。排他写入确保重复执行会立即失败，而非覆盖后假通过。
        source_id = str(uuid4())
        ctx.sources[source_id] = AuthorizedInput(
            ctx.run_id, ctx.owner, {"rows": [[18]], "resultId": source_id}
        )
        tool = SimpleNamespace(
            tool=SimpleNamespace(name="python_analysis"),
            args={"source_query_id": source_id, "code": "export_csv(rows)"},
        )

        async def write_once(args, context):
            with report_path.open("xb") as stream:
                stream.write(report_bytes)
            return ExecutionReceipt(
                context.call_id,
                "ok",
                "confirmed",
                {"id": report_id},
                source_deps=({"kind": "retail", "connection": "report", "revision": 1},),
            )

        receipt = await evidence.invoke_with_evidence(tool, ctx, write_once)
        assert isinstance(receipt.payload, dict)
        if receipt.payload.get("reused"):
            assert receipt.payload["result"]["artifacts"] == [report_id]
            return True
        ref = ArtifactRef(
            report_id,
            report_path.name,
            "text/csv",
            ctx.run_id,
            ctx.step_id,
            ctx.call_id,
            len(report_bytes),
            sha256(report_bytes).hexdigest(),
        )
        result = ToolExecutionResult(
            ctx.call_id,
            "ok",
            "confirmed",
            payload=receipt.payload,
            artifacts=(ref,),
            artifact_status="ready",
        )
        accepted = await evidence.accept_effect(tool, ctx, receipt, result)
        assert isinstance(accepted.payload, dict) and accepted.payload["evidenceIds"]
        return False

    def attach(ctx, journal):
        with pg.transaction() as tx:
            _, run = pg.lock(tx, ctx.run_id)
            run.config_snapshot = {
                **run.config_snapshot,
                "goal": controller.binding(controller.current(tx, sid)),
            }
        journal.goal_bound = True

    with turn(pg, sid) as (ctx, journal):
        bind(pg, ctx, journal)
        sale = await evidence.invoke_with_evidence(prepared, replace(ctx, call_id="sales"), query)
        assert isinstance(sale.payload, dict)
        first = sale.payload["evidenceIds"]
        item = ledger.remember(
            journal,
            ctx,
            "query:stock",
            {
                "title": "敏感库存",
                "sourceRefs": [{"kind": "retail", "connection": "stock", "revision": 1}],
            },
        )
        assert item
        operation(
            ctx,
            journal,
            "r",
            op="record",
            items=[
                {"type": "todo", "key": "campaign", "title": "复核营销", "evidenceIds": first},
                {
                    "type": "conclusion",
                    "key": "stock",
                    "title": "敏感库存结论",
                    "evidenceIds": [item[0]],
                },
            ],
        )
        assert not await report(replace(ctx, call_id="write"))
    pause_and_resume(ctx)
    with turn(pg, sid, 2) as (ctx, journal):
        attach(ctx, journal)
        assert "复核营销" in (anchor.assemble(journal, ctx.trusted, None) or "")
        hit = await evidence.invoke_with_evidence(prepared, replace(ctx, call_id="new"), query)
        assert isinstance(hit.payload, dict)
        assert hit.payload["reused"] and hit.payload["evidenceIds"] != first
        with pg.transaction() as tx:
            _, run = pg.lock(tx, ctx.run_id)
            [source] = ledger.evidence(pg, tx, run, hit.payload["evidenceIds"], ctx.trusted)
            assert source["result"]["rows"] == [[18]]
        operation(
            ctx,
            journal,
            "v",
            op="record",
            items=[
                {
                    "type": "conclusion",
                    "key": "verify",
                    "title": "销售确认",
                    "acceptanceIds": ["a1"],
                    "evidenceIds": hit.payload["evidenceIds"],
                }
            ],
        )
        assert len(physical) == 1
    del revisions["stock"]
    revisions["sales"] = 2
    for i in (3, 4):
        pause_and_resume(ctx)
        with turn(pg, sid, i) as (ctx, journal):
            attach(ctx, journal)
            text = anchor.assemble(journal, ctx.trusted, None)
            assert text and "敏感库存" not in text and "销售确认" not in text
            if i == 3:
                assert "连接版本变化" in text
            assert await report(replace(ctx, call_id="reuse"))
            assert report_path.read_bytes() == report_bytes
            await evidence.invoke_with_evidence(prepared, replace(ctx, call_id="retry"), query)
    assert len(physical) == 2


@pytest.mark.anyio
async def test_child_endpoint_filters_siblings_and_rechecks_current_access(pg):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from compass_agent.api.goals import router
    from compass_agent.api.runs import require_run_context
    from compass_agent.api.sessions import runtime
    from compass_agent.main import model_error_handler
    from compass_agent.models.errors import ModelError
    from compass_agent.runtime.message_reader import MessageReader
    from compass_agent.runtime.public_visibility import managed_events
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    # 只替换上游身份与授权服务。快照、密文恢复、会话归属和子树筛选走真实实现。
    access = SimpleNamespace(
        check=AsyncMock(), visibility=AsyncMock(return_value={"details": True})
    )
    service_api = SimpleNamespace(store=pg, reader=MessageReader(pg), access=access)
    app = FastAPI()
    app.include_router(router)
    app.add_exception_handler(ModelError, model_error_handler)
    app.dependency_overrides[runtime] = lambda: service_api
    cid, peer = str(uuid4()), str(uuid4())
    with turn(pg, uuid4()) as (ctx, _):
        identity = ctx.trusted
        app.dependency_overrides[require_run_context] = lambda: identity
        with pg.transaction() as tx:
            _, run = pg.lock(tx, ctx.run_id)
            objects = {}
            for name, child in (("库存", cid), ("转化", peer)):
                node = str(uuid4())
                event = {
                    "type": "view.upsert",
                    "payload": {
                        "kind": "execution.node",
                        "objectId": node,
                        "revision": 1,
                        "value": {
                            "id": node,
                            "revision": 1,
                            "kind": "subagent",
                            "status": "running",
                            "startedAtMs": 1,
                            "title": name,
                            "subagent": {"name": name, "childRunId": child},
                        },
                    },
                }
                (public,) = managed_events(pg, tx, run, [event])
                objects[node] = public["payload"]
                assert "childRunId" not in objects[node]["value"]["subagent"]
                tx.flush()
            run.public_view = {**run.public_view, "objects": objects}
    path = f"/v1/analysis/runs/{ctx.run_id}/children/"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(path + cid)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        assert [n["title"] for n in response.json()["nodes"]] == ["库存"]
        assert peer not in response.text
        assert (await client.get(path + str(uuid4()))).status_code == 404
        # 同一用户的另一个真实父 Run 也不能读取原分支，避免只验证不存在的 ID。
        with turn(pg, uuid4()) as (other_parent, _):
            swapped = await client.get(f"/v1/analysis/runs/{other_parent.run_id}/children/{cid}")
            assert swapped.status_code == 404 and "库存" not in swapped.text
        identity = ctx.trusted.model_copy(update={"actor_user_id": uuid4()})
        denied = await client.get(path + cid)
        assert denied.status_code == 404 and "库存" not in denied.text
        for field in ("tenant_id", "workspace_id"):
            foreign = ctx.trusted.scope.model_copy(update={field: uuid4()})
            identity = ctx.trusted.model_copy(update={"scope": foreign})
            denied = await client.get(path + cid)
            assert denied.status_code == 404 and "库存" not in denied.text
        identity = ctx.trusted
        access.visibility.return_value = {"details": False}
        denied = await client.get(path + cid)
        assert denied.status_code == 404 and "库存" not in denied.text


@pytest.mark.anyio
async def test_goal_charges_accepted_parent_child_and_summary_once(pg):
    from compass_agent.harness.autonomy import AutonomyBudget, AutonomyLimits
    from compass_agent.runtime.entities import AgentStep

    sid = uuid4()
    with turn(pg, sid) as (ctx, journal):
        gid = bind(pg, ctx, journal)
        with pg.transaction() as tx:
            goal = controller.current(tx, sid)
            goal.budget = {**goal.budget, "tokens": 10000}

        # 在真实的步骤与尝试表写入固定模型用量，跨过预算后核对归集与超额。
        both_running = asyncio.Barrier(2)

        async def charge(kind, key, amount):
            budget = AutonomyBudget((), AutonomyLimits())

            async def result():
                if key.startswith("child-"):
                    # 必须两个子步骤都已派发才允许返回，重叠执行也要逐笔归集。
                    await asyncio.wait_for(both_running.wait(), 10)
                budget.tokens += amount
                budget.cost_microusd += amount * 2
                return {"status": "completed"}

            await journal.call(kind, key, {}, result, dict, budget=budget)

        await charge("model", "parent-model", 5000)
        with pg.transaction() as tx:
            parent_id = tx.scalar(select(AgentStep.id).where(AgentStep.run_id == ctx.run_id))
        token = journal.parent.set(parent_id)
        try:
            await asyncio.gather(
                charge("model", "child-stock", 2000),
                charge("model", "child-conversion", 2500),
            )
        finally:
            journal.parent.reset(token)
        await charge("history_summary", "summary", 800)
        # 读取同一条已接受回执，不能再调模型或生成另一笔用量。
        await charge("history_summary", "summary", 800)
        publish_pending(pg, ctx.run_id)
    for _ in range(2):
        controller.process(pg, sid, gid)
        current = service.view(pg, sid, ctx.trusted)["goal"]
        assert current["status"] == "budget_limited"
        assert current["usage"]["tokens"] == 10300
        assert current["usage"]["costMicrousd"] == 20600
        assert current["usage"]["overrun"]


async def approve_goal(pg, sid, ordinal, draft):
    """沿用同一条真实的审批和幂等重放路径，供固定响应与实模验收复用。"""
    import json
    from dataclasses import replace

    from compass_agent.models.errors import ModelError
    from compass_agent.runtime.hitl import HumanDecisions
    from compass_agent.schemas import DecisionCommand, RunWaiting
    from compass_agent.tools.builtin import goal

    from tests.test_tool_dispatcher import call, dispatcher

    with turn(pg, sid, ordinal) as (ctx, journal):
        ctx = replace(ctx, call_id="propose", visible_names=frozenset({"goal"}))

        async def checkpoint():
            return {"ready": True}

        await journal.call("tool", "test-goal", {}, checkpoint, dict)
        tools = dispatcher(goal.register())
        prepared = tools.prepare(call("goal", ctx.call_id, json.dumps(draft)), ctx)
        prepared = await tools.prepare_approval(prepared, ctx)
        pending = tools.admission(prepared, ctx)
        assert pending and pending.proposal
        wid = uuid4()
        waiting = RunWaiting.model_validate(
            {
                "runId": str(ctx.run_id),
                "waitId": str(wid),
                "status": "waiting",
                "proposal": pending.proposal,
            }
        )
        hitl = HumanDecisions(pg)
        hitl.wait(ctx.run_id, journal.epoch, waiting, journal.pending_proposal)
        card = hitl.get(ctx.run_id, wid, ctx.trusted, may_approve=True)
        assert card.goal and card.goal.budget.max_rounds == 3
        before = service.view(pg, sid, ctx.trusted)["goal"]
        if draft.get("goalId"):
            assert before["status"] == "paused" and before["revision"] == draft["expectedRevision"]
        else:
            assert before is None
        other = ctx.trusted.model_copy(update={"actor_user_id": uuid4()})
        with pytest.raises(ModelError, match="not_found"):
            hitl.get(ctx.run_id, wid, other, may_approve=True)
        choice = DecisionCommand.model_validate(
            {
                "decisionId": uuid4(),
                "requestId": uuid4(),
                "expectedVersion": card.run_version,
                "waitId": wid,
                "proposalId": card.proposal_id,
                "proposalRevision": card.proposal_revision,
                "proposalDigest": card.proposal_digest,
                "decision": "approve",
            }
        )
        # 即使同工作区成员取得整张确认卡，也不能代替目标所有者提交决定。
        with pytest.raises(ModelError, match="not_found"):
            hitl.decide(ctx.run_id, choice, other, may_approve=True)
        hitl.decide(ctx.run_id, choice, ctx.trusted, may_approve=True)
        journal.epoch = pg.read_run(ctx.run_id).execution_epoch
        assert journal.pending_proposal
        journal.approved_proposals = [{**journal.pending_proposal, "actionId": card.action_id}]
        assert tools.admission(prepared, ctx) is None
        first = await goal.execute(prepared.args, ctx)
        repeated = await goal.execute(prepared.args, ctx)
        assert first.payload == repeated.payload
        updated = service.view(pg, sid, ctx.trusted)["goal"]
        assert updated["revision"] == draft.get("expectedRevision", 0) + 1
        assert updated["contract"]["objective"] == draft["contract"]["objective"]
        publish_pending(pg, ctx.run_id)

    return ctx


async def three_rounds(pg, generate):
    """用相同的目标控制、租约、日志和收尾指令驱动本地或显式授权的真实模型。"""
    import time
    from dataclasses import replace
    from datetime import timedelta
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch

    from compass_agent.goal import anchor
    from compass_agent.harness.autonomy import AutonomyBudget, AutonomyLimits
    from compass_agent.runtime.journal import ExecutionJournal
    from compass_agent.runtime.store import now

    from tests.test_goal import PROPOSE

    sid = uuid4()
    started = time.monotonic()
    ctx = await approve_goal(pg, sid, 1, PROPOSE)
    trusted = ctx.trusted
    total = 0

    def act(action):
        snapshot = service.view(pg, sid, trusted)["goal"]
        cmd = GoalAction.model_validate(
            {
                "action": action,
                "requestId": uuid4(),
                "expectedRevision": snapshot["revision"],
                "goalId": snapshot["goalId"],
            }
        )
        return controller.act(pg, trusted, sid, cmd)

    for number in (1, 2, 3):
        controller.tick(pg)
        with pg.transaction() as tx:
            run = controller.latest(tx, sid)
            assert run.config_snapshot["goal"]["round"] == number
        epoch = pg.claim(run.id, uuid4())
        publisher = SimpleNamespace(require_owner=lambda: None, flush=AsyncMock())
        journal = ExecutionJournal(pg, publisher, run.id, epoch)
        if number == 1:
            operation(
                replace(ctx, run_id=run.id),
                journal,
                "follow-up",
                op="record",
                items=[
                    {"type": "todo", "key": "marketing", "title": "复核营销投放"},
                ],
            )
        budget = AutonomyBudget((), AutonomyLimits())
        prefix = anchor.assemble(journal, trusted, budget)
        assert prefix and "复核营销投放" in prefix
        if number == 3:
            assert "限定华东销售分析" in prefix and "收尾" in prefix
        prompt = (
            prefix + "\n合成业务数据。华东销售已核对，合计18万元。营销投放尚未核对。"
            "请按目标状态用中文简短汇报，不得编造。"
        )

        async def invoke(number=number, prompt=prompt, budget=budget):
            answer, tokens = await generate(number, prompt)
            budget.tokens += tokens
            budget.attempts += 1
            return {"status": "completed", "text": answer}

        result = await journal.call(
            "model",
            f"model:{number}",
            {"request": {"messages": [{"role": "user", "content": prompt}]}},
            invoke,
            dict,
            budget=budget,
        )
        total += budget.tokens
        assert budget.tokens > 0 and result["text"]
        if number == 2:
            # 模型步骤已接受，父 Run 尚未提交终态。插话必须在提交回答前优先取消。
            assert act("interrupt")["control"] == "cancel"
        pg.finish(run.id, epoch, "completed", answer=result["text"] if number != 2 else None)
        publish_pending(pg, run.id)
        if number == 1:
            # 模拟三小时后恢复，清空连接池并从 PostgreSQL 重新读取，避免依赖进程内缓存。
            start = now()
            act("pause")
            controller.tick(pg)
            pg.engine.dispose()
            with patch.object(controller, "now", return_value=start + timedelta(hours=3)):
                assert service.view(pg, sid, trusted)["goal"]["reasonCode"] == "user_paused"
                act("resume")
                with pg.transaction() as tx:
                    assert controller.current(tx, sid).updated_at >= start + timedelta(hours=3)
        if number == 2:
            assert pg.read_run(run.id).status == "canceled"
            controller.tick(pg)
            old = service.view(pg, sid, trusted)["goal"]
            assert old["status"] == "paused" and old["usage"]["rounds"] == 2
            await approve_goal(
                pg,
                sid,
                4,
                {
                    **PROPOSE,
                    "goalId": old["goalId"],
                    "expectedRevision": old["revision"],
                    "contract": {**PROPOSE["contract"], "objective": "限定华东销售分析"},
                },
            )
    controller.tick(pg)
    controller.tick(pg)
    state = service.view(pg, sid, trusted)
    final = state["goal"]
    assert state["runId"] == str(run.id) and not state["automatic"]
    assert final["status"] == "budget_limited" and final["usage"]["rounds"] == 3
    assert final["usage"]["tokens"] == total
    assert "18" in result["text"] and "营销" in result["text"]
    assert any(word in result["text"] for word in ("下一步", "建议", "接下来"))
    print("TC-07", final["usage"], "耗时（秒）", round(time.monotonic() - started, 2))
    return final


@pytest.mark.anyio
async def test_live_goal_with_local_model(pg):
    import os

    import httpx

    if os.environ.get("COMPASS_TEST_GOAL_OLLAMA") != "1":
        pytest.skip("显式启用本机 Ollama 后执行三轮真实模型验收")
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:18275", timeout=100, trust_env=False
    ) as client:

        async def generate(number, prompt):
            response = await client.post(
                "/api/chat",
                json={
                    "model": "qwen2.5:7b",
                    "messages": [{"role": "user", "content": prompt}],
                    "stream": False,
                    "options": {"temperature": 0, "num_predict": 192},
                },
            )
            data = response.raise_for_status().json()
            text = data["message"]["content"]
            used = data["prompt_eval_count"] + data["eval_count"]
            print("本地模型", number, used, text)
            return text, used

        await three_rounds(pg, generate)
