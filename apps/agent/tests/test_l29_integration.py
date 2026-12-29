"""真实个人 Agent、PostgreSQL 及持久化回放。真实 OpenSandbox 计算，模型与授权使用受控响应。"""

import asyncio
import inspect
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import pytest
from compass_agent.api import contextops, runs, sessions
from compass_agent.data_connections.entities import DataConnection
from compass_agent.models.errors import ModelError
from compass_agent.runtime.entities import AgentArtifact
from compass_agent.schemas import ContextFilters, ContextFlow, ContextSkillsOverview
from compass_agent.tools.mcp.repository import McpRepository
from fastapi import Response
from psycopg import sql
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from starlette.requests import Request

from tests.skill_eval import analysis, delivery
from tests.skill_eval.analysis import margin
from tests.skill_eval.delivery import export
from tests.test_agent_run import CHAT
from tests.test_database_tools_integration import targets as targets
from tests.test_durable_runtime_integration import command, decision, execute
from tests.test_generic_database_integration import data_source as data_source
from tests.test_goal_sources_integration import business as business
from tests.test_l27_acceptance_integration import Replay, advance, replica, tool, work_prefix
from tests.test_l28_runtime_integration import (
    FINISH,
    SCHEDULE,
    PluginReplay,
    connect,
    endpoint,
    native,
    reply,
)
from tests.test_tool_runtime_integration import real_backend

SKILL = "anomaly_attribution"
KEY = "builtin:" + SKILL
REF = "references/gross_margin_mix_tree.md"


async def grants(context):
    return dict(analysis=True, model=True, semantic_read=True, semantic_query=True, plugins=False)


def test_manual_and_model_loading(data_source):
    engine, connections, _ = data_source

    async def scenario():
        async with replica(engine, connections.key) as runtime:
            runtime.access.capabilities = grants
            replay = Replay(
                runtime,
                (tool("load_skill", "activate", skill_id=SKILL),),
                (tool("load_skill", "tree", skill_id=KEY, path=REF),),
                (tool("load_skill", "again", skill_id=SKILL, path=REF),),
                FINISH,
                (tool("final_answer", "checked", mode="plain"),),
                "缺少口径与事件资料，暂时无法断定成因。",
            )
            result = await execute(
                runtime, command(question="本期毛利率为什么下降？"), replay.worker(scene="SC-03")
            )
            assert result.status == "completed"
            frames = [p[1] for p in replay.requests]
            assert len(frames) == 6
            assert len({f.messages[0].content for f in frames[:4]}) == 1

            assert reply(frames[1], "activate")["skillId"] == KEY
            assert "Kitagawa" in reply(frames[2], "tree")["content"]
            assert reply(frames[3], "again")["status"] == "already_loaded_in_run"
            assert "switch_tool" in str(frames[4].messages)
            auto = Replay(runtime, FINISH, "本期销售额待核对。")
            fast = await execute(runtime, command(question="本期销售额是多少？"), auto.worker())
            assert fast.status == "completed"
            system = auto.requests[0][1].messages[0].content
            assert (
                KEY in system and "锁定基线" not in system and "优先使用 load_skill" not in system
            )
            manual = Replay(
                runtime,
                FINISH,
                (tool("final_answer", "second", mode="plain"),),
                "请先提供分析范围。",
            )
            chosen = await execute(
                runtime,
                command(
                    question="请说明异常原因", constraints={"toolSelection": {"skillIds": [SKILL]}}
                ),
                manual.worker(),
            )
            assert chosen.status == "completed"
            assert "锁定基线" in manual.requests[0][1].messages[0].content
            async with asyncio.timeout(5):
                while True:
                    view = ContextSkillsOverview.model_validate(
                        contextops.skills(runtime, CHAT, ContextFilters())
                    )
                    if view.activations >= 2:
                        break
                    await asyncio.sleep(0.05)
            assert view.triggers == {"scene_hinted": 1, "slash_manual": 1}
            assert view.funnel[:3] == [3, 2, 1]
            # 普通成员即便伪造成员筛选条件，也不能读取另一人的窗口。
            other = CHAT.model_copy(update={"actor_user_id": uuid4()})
            filters = ContextFilters(actor_id=CHAT.actor_user_id, skill_id=KEY)

            def activations(ctx):
                return ContextSkillsOverview.model_validate(
                    contextops.skills(runtime, ctx, filters)
                ).activations

            assert activations(other) == 0
            assert activations(other.model_copy(update={"purpose": "contextops_admin"})) == 2
            foreign = CHAT.scope.model_copy(update={"workspace_id": uuid4()})
            assert activations(CHAT.model_copy(update={"scope": foreign})) == 0
            flow = ContextFlow.model_validate(contextops.flow(result.id, runtime, CHAT))
            assert any(n.skill_trace and n.skill_trace.completionRetried for n in flow.nodes)

    asyncio.run(scenario())


def test_resume_after_approval(data_source):
    engine, connections, _ = data_source
    repo = McpRepository(engine, connections.key)

    async def allowed(context):
        return {**await grants(context), "plugins": True}

    async def scenario():
        async with endpoint() as server:
            async with replica(engine, connections.key, distributed=True) as runtime:
                runtime.access.capabilities = allowed
                await connect(repo, server, approval=True)
                accepted = runtime.store.submit(
                    command(question="毛利率变动原因和排期"),
                    CHAT,
                    run_environment={
                        "tenantName": "测试",
                        "workspaceName": "验收",
                        "timezone": "Asia/Shanghai",
                    },
                )
                identifier = UUID(accepted["runId"])
                replay = PluginReplay(
                    runtime,
                    repo,
                    (tool("load_skill", "a", skill_id=SKILL, path=REF),),
                    (tool("tool_search", "find", query="select:公司零售/" + SCHEDULE),),
                    native("find", SCHEDULE),
                )
                paused = await advance(runtime, identifier, replay)
                assert paused.status == "waiting", (paused.status, paused.reason_code)
                before = replay.requests[-1][1]
            async with replica(engine, connections.key, distributed=True) as runtime:
                runtime.access.capabilities = allowed
                runtime.hitl.decide(
                    identifier,
                    decision(runtime, runtime.store.read_run(identifier)),
                    CHAT,
                    may_approve=True,
                    boot_id=runtime.boot_id,
                )
                replay = PluginReplay(
                    runtime,
                    repo,
                    (tool("load_skill", "read", skill_id=KEY, path=REF),),
                    FINISH,
                    (tool("final_answer", "close", mode="plain"),),
                    "已核对排期。",
                )
                result = await advance(runtime, identifier, replay)
                assert result.status == "completed", (result.status, result.reason_code)
                after = replay.requests[0][1]
                assert work_prefix(after) == work_prefix(before)
                assert after.messages[0].content == before.messages[0].content
                assert reply(replay.requests[1][1], "read")["status"] == "already_loaded_in_run"

    asyncio.run(scenario())


def sandbox_program(rows, raw):
    # 复用评测计算公式，沙箱仅携带维度标签与对账数据，收入和成本必须来自 SQL 结果。
    source = "import hashlib,struct,zlib,json\nfrom pathlib import Path\n" + "\n".join(
        inspect.getsource(f)
        for f in [
            analysis.total,
            analysis.by_month,
            analysis.margin,
            delivery.waterfall,
            delivery.export,
        ]
    )
    source += (
        "\nlookup="
        + repr([r["category_name"] for r in rows])
        + "\nsubset="
        + repr({"ledger": raw["ledger"], "discount": raw["discount"], "margin": []})
        + "\n"
    )
    source += """
for m, records in data["rows"]:
    for record in records.split(";"):
        n, rev,cost,units,delivered=map(int,record.split(","))
        subset["margin"].append(dict(m=int(m),category_name=lookup[n],rev=rev,cost=cost,
                                     units=units,delivered=delivered))
assert len(subset["margin"])==len(lookup)
result=margin(subset,8)
export(Path(artifacts_dir),result)
"""
    return source


def test_skill_files_and_source_revocation(business, tmp_path, monkeypatch):
    _, connections, _, generic, admin_tx = business
    engine = connections.engine
    # 同一只读账号在夹具中还有普通连接，去掉这个别名让按表路由只命中零售连接。
    admin_tx.execute("DELETE FROM data_connection WHERE id = %s", (generic.connection_id,))
    admin = urlsplit(os.environ["AGENT_TEST_ADMIN_URL"])
    monkeypatch.setenv("COMPASS_RETAIL_ALLOWED_ENDPOINTS", f"{admin.hostname}:{admin.port or 5432}")
    raw = json.loads((Path(__file__).parent / "skill_eval/retail.json").read_text(encoding="utf8"))
    facts = margin(raw, 8)
    hashes = export(tmp_path, facts)
    blobs = {k: (tmp_path / k).read_bytes() for k in hashes}
    # 用可复核行级权限的零售连接；普通临时查询只在当前执行周期内有效。
    admin_tx.execute(
        "CREATE TABLE core.margin (tenant_id smallint, region_id bigint, "
        "m int, rev bigint, cost bigint, line int, units int, delivered bigint)"
    )
    admin_tx.execute("ALTER TABLE core.margin ENABLE ROW LEVEL SECURITY")
    admin_tx.execute(
        "CREATE POLICY scoped ON core.margin FOR SELECT USING (sec.allowed(tenant_id,region_id))"
    )
    admin_tx.execute(
        sql.SQL("GRANT SELECT ON core.margin TO {}").format(sql.Identifier(generic.role))
    )
    rows = [r for r in raw["margin"] if r["m"] in [7, 8]]
    with admin_tx.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO core.margin VALUES (101,1,%s,%s,%s,%s,%s,%s)",
            [
                (r["m"], r["rev"], r["cost"], i, r["units"], r["delivered"])
                for i, r in enumerate(rows)
            ],
        )
    backend = real_backend(engine)
    backend.image = os.environ.get("COMPASS_SANDBOX_IMAGE", backend.image)
    source = sandbox_program(rows, raw)

    async def denied(context):
        return {**await grants(context), "semantic_query": False}

    async def scenario():
        async with replica(engine, connections.key) as runtime:
            runtime.access.capabilities = denied
            assert not (await sessions.skills(CHAT, runtime, Response()))["items"]
            # 绕过菜单提交时服务端仍必须拒绝，不能把隐藏项静默当成普通问答。
            forbidden = Replay(runtime, FINISH, "不可达")
            blocked = await execute(
                runtime,
                command(question="解释变动", constraints={"toolSelection": {"skillIds": [KEY]}}),
                forbidden.worker(),
            )
            assert blocked.status == "failed" and not forbidden.requests
            runtime.access.capabilities = grants
            response = Response()
            assert (await sessions.skills(CHAT, runtime, response))["items"][0]["id"] == KEY
            assert "no-store" in response.headers["Cache-Control"]
            replay = PluginReplay(
                runtime,
                McpRepository(engine, connections.key),
                (tool("load_skill", "active", skill_id=SKILL),),
                (tool("load_skill", "branch", skill_id=KEY, path=REF),),
                (
                    tool(
                        "database_query",
                        "source",
                        # 每月一行有序明细，保留分解所需数据且不超出 SQL 预览限制。
                        sql="SELECT m, string_agg(concat_ws(',',line,rev,cost,units,delivered),"
                        "';' ORDER BY line) AS records FROM core.margin GROUP BY m ORDER BY m",
                    ),
                ),
                lambda request: (
                    tool(
                        "python_analysis",
                        "calc",
                        source_query_id=reply(request, "source")["resultId"],
                        code=source,
                    ),
                ),
                FINISH,
                (tool("final_answer", "second", mode="plain"),),
                "销售结构变化拉低毛利率，还需核对业务事件。",
            )
            worker = replay.worker(scene="SC-02")
            monkeypatch.setattr(worker.tool_loader, "sandbox", backend)
            result = await execute(
                runtime, command(question="分析毛利率结构变动并输出诊断报告"), worker
            )
            assert result.status == "completed", (
                result.reason_code,
                len(replay.requests),
                reply(replay.requests[3][1], "source"),
            )
            with Session(engine, expire_on_commit=False) as tx:
                files = tx.scalars(
                    select(AgentArtifact).where(AgentArtifact.run_id == result.id)
                ).all()
            assert {item.name: item.sha256 for item in files} == hashes, reply(
                replay.requests[4][1], "calc"
            )
            request = Request(
                {
                    "type": "http",
                    "app": type(
                        "App", (), {"state": type("State", (), {"durable_runtime": runtime})}
                    ),
                    "query_string": b"disposition=inline",
                }
            )
            for item in files:
                assert item.scope["skill_id"] == KEY and item.scope["source_refs"]
                delivered = await runs.read_artifact(result.id, item.id, request, CHAT)
                assert delivered.headers["X-Compass-Artifact"] == "skill"
                assert delivered.body == blobs[item.name]
            async with asyncio.timeout(5):
                while True:
                    view = ContextSkillsOverview.model_validate(
                        contextops.skills(runtime, CHAT, ContextFilters())
                    )
                    if view.artifactCount:
                        break
                    await asyncio.sleep(0.05)
            assert view.triggers == {"model_auto": 1}
            assert view.artifactCount == 4
            with engine.begin() as tx:
                tx.execute(update(DataConnection).values(revision=DataConnection.revision + 1))
            for item in files:
                with pytest.raises(ModelError) as error:
                    await runs.read_artifact(result.id, item.id, request, CHAT)
                assert error.value.status == 403

    asyncio.run(scenario())
