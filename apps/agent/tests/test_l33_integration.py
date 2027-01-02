"""固定路由与模型响应，生产查询、授权范围、发布和 Memory 均走本机隔离服务。"""

import asyncio
import json
import os
import statistics
from dataclasses import replace
from typing import Any, cast
from unittest.mock import AsyncMock
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import psycopg
import pytest
from compass_agent.memory import extractor
from compass_agent.memory.client import MemoryClientScope, MemoryServiceClient
from compass_agent.memory.extractor import PROMPT
from compass_agent.promptops.starter_catalog import starter_cards
from cryptography.fernet import Fernet
from psycopg import sql
from sqlalchemy.orm import Session

from tests.test_agent_run import CHAT, model_result
from tests.test_database_tools_integration import db
from tests.test_database_tools_integration import targets as targets
from tests.test_generic_database_integration import data_source as data_source
from tests.test_l27_acceptance_integration import Replay, advance, replica, tool
from tests.test_l28_runtime_integration import FINISH, reply
from tests.test_l32_integration import memory_case as memory_case
from tests.test_l32_integration import submit

PREF = "以后汇报先列动作清单"
TRACE = "十月华东区毛利下降主要来自退款增加"
IDEA = "要不 11 月试试收紧满减"
QUERY = "SELECT region, period, gross, refunds FROM analytics_978.margin"
QUESTION = f"对比华东区九月和十月的毛利并明确原因。{PREF}。{IDEA}"


class Analysis(Replay):
    def __init__(self, runtime, question):
        super().__init__(runtime)
        self.question = question
        self.queried = False
        self.calls = 0
        self.release = asyncio.Event()
        self.started = asyncio.Event()
        self.sql = ""
        self.fact = None

    def worker(self, **kwargs):
        service = super().worker(scene="SC-02")
        routing = cast(Any, service.routing)
        selected = routing.selected
        routing.selected = replace(
            selected,
            deliverable="data_analysis",
            features=selected.features.model_copy(
                update={"response_mode": "answer", "difficulty": "L3"}
            ),
        )
        return service

    async def run(self, prepared, request, **kwargs):
        if request.messages[0].content == PROMPT:
            self.calls += 1
            self.started.set()
            await self.release.wait()
            event = json.loads(request.messages[-1].content)
            fact = event["evidence_ids"][0]
            data = [
                dict(memory_type="action_tracking", content=IDEA, confidence=0.99),
                dict(
                    memory_type="decision_trace",
                    content=TRACE,
                    confidence=0.99,
                    evidence_id="unknown",
                ),
                dict(
                    memory_type="decision_trace", content=TRACE, confidence=0.85, evidence_id=fact
                ),
                dict(memory_type="user_preference", content=PREF, confidence=0.85),
            ]
            return model_result(text=json.dumps({"items": data}, ensure_ascii=False))
        if request.output_format == "schema":
            record = next(
                reply(req, "read")
                for _, req, _ in self.requests
                if any(m.tool_call_id == "read" for m in req.messages)
            )
            print("查证", record["rowCount"], record["resultId"])
            assert record["rowCount"] == (2 if " WHERE " in self.sql else 4)
            self.fact = record["resultId"]
            source = {"factRef": self.fact, "columns": record["columns"]}
            summary = TRACE if "华东区" in self.question else "已核对所有区域的毛利"
            draft = {
                "title": "区域毛利",
                "summary": summary,
                "scope": "九月和十月",
                "body": summary,
                "views": [{"kind": "table", "title": "毛利和退款", **source}],
            }
            return model_result(text=json.dumps(draft, ensure_ascii=False))
        if not self.queried and any(t.function.name == "database_query" for t in request.tools):
            self.queried = True
            content = str(request.messages)
            assert "默认全量口径" in content
            self.sql = QUERY + (" WHERE region='华东'" if "华东区" in self.question else "")
            self.results.append((tool("database_query", "read", sql=self.sql),))
            return await super().run(prepared, request, **kwargs)
        return model_result(text="核对完成。")


def test_verified_analysis(data_source):
    base = os.environ.get("MEMORY_API_URL", "")
    if not base or os.getenv("MEMORY_ACCEPTANCE") != "true":
        pytest.skip("需要本机 Memory 验收库")
    assert urlsplit(base).hostname == "127.0.0.1"
    # 撤销会留下 90 天负反馈。每次独立的用户必须保留这一真实约束。
    actor = CHAT.model_copy(update={"actor_user_id": uuid4()})
    engine, connections, _ = data_source
    target = urlunsplit(
        urlsplit(os.environ["AGENT_TEST_ADMIN_URL"])._replace(path="/" + engine.url.database)
    )
    with psycopg.connect(db.dsn(target), autocommit=True) as conn:
        conn.execute(
            "CREATE TABLE analytics_978.margin(region text,period text,gross int,refunds int)"
        )
        conn.execute("""INSERT INTO analytics_978.margin VALUES
         ('华东','九月',90,10),('华东','十月',60,40),('华南','九月',80,20),('华南','十月',80,20)""")
        role = conn.execute("""SELECT grantee FROM information_schema.role_table_grants
                  WHERE table_schema='analytics_978' AND table_name='daily_fact'
                   AND grantee LIKE 'generic978_%'""").fetchone()
        assert role
        conn.execute(
            sql.SQL("GRANT SELECT ON analytics_978.margin TO {}").format(sql.Identifier(role[0]))
        )

    async def scenario():
        async with replica(engine, connections.key, distributed=True) as runtime:
            client = MemoryServiceClient(
                MemoryClientScope.from_context(actor), base, os.environ["MEMORY_INTERNAL_TOKEN"]
            )

            async def run(question, enabled):
                replay = Analysis(runtime, question)
                receipt = await advance(runtime, submit(runtime, actor, question), replay)
                print(
                    "终态",
                    receipt.id,
                    receipt.status,
                    receipt.reason_code,
                    replay.sql,
                    len(replay.requests),
                )
                assert receipt.status == "completed" and replay.queried and replay.fact
                if enabled:
                    # 模型被主动阻塞时，主答复和数据库终态仍已提交。
                    await asyncio.wait_for(replay.started.wait(), 4)
                    replay.release.set()
                if runtime.memory_tasks:
                    await asyncio.gather(*runtime.memory_tasks)
                assert replay.calls == int(enabled)
                return receipt, replay

            await client.request("PUT", "settings", {"auto_extract_enabled": True})
            first, replay = await run(QUESTION, True)
            rows = (await client.request("GET", "items?source_run_id=" + str(first.id)))["items"]
            print("写入", [(r["memory_type"], r["source_type"], r["confidence"]) for r in rows])
            assert {r["content"] for r in rows} == {TRACE, PREF}
            assert all(r["source_session_id"] == str(first.session_id) for r in rows)
            assert TRACE not in str(await client.preload())
            await client.request("PUT", "settings", {"auto_extract_enabled": False})
            try:
                for question in ("这次查全国大盘各区毛利", "核查毛利和退款"):
                    _, check = await run(question, False)
                    assert check.sql == QUERY and PREF in str(check.requests[0][1].messages)
            finally:
                await client.request("PUT", "settings", {"auto_extract_enabled": True})
                for row in rows:
                    await client.forget(row["id"])
            await exercise_starters(runtime, base, engine)
            if os.getenv("MEMORY_BENCHMARK") == "true":
                # 交错顺序消除预热和漂移。按同一数据库时钟计主运行耗时，不包含等待后台任务。
                samples = {False: [], True: []}
                for flag in [True, False, False, True] * 10:
                    runtime.store.source_settings.compass_memory_async_extract_enabled = flag
                    record, _ = await run(QUESTION, flag)
                    samples[flag].append(
                        (record.finished_at - record.created_at).total_seconds() * 1000
                    )
                for flag, times in samples.items():
                    print(
                        "主流程(ms)",
                        flag,
                        times,
                        "p95",
                        statistics.quantiles(times, n=20, method="inclusive")[-1],
                    )

    asyncio.run(scenario())


async def exercise_starters(runtime, base, engine):
    # 从实际发布版本读取案例。问句经正式提交入口处理，不存在按课次直写记忆的捷径。
    actor = CHAT.model_copy(update={"actor_user_id": uuid4()})
    client = MemoryServiceClient(
        MemoryClientScope.from_context(actor), base, os.environ["MEMORY_INTERNAL_TOKEN"]
    )
    with Session(engine) as tx:
        cards = starter_cards(tx, actor)
        group = next(g for g in cards.analysis if g.title.startswith("第 33 课"))
        assert all(not entry.constraints for entry in group.suggestions)
        initial, change, analysis, full = [entry.question for entry in group.suggestions]

    def save(key, content, kind="user_preference"):
        return (tool("memory_save", key, scope_level="user", memory_type=kind, content=content),)

    async def turn(question, replay):
        run = await advance(runtime, submit(runtime, actor, question), replay)
        print("首页案例", run.id, run.status)
        assert run.status == "completed"
        if runtime.memory_tasks:
            await asyncio.gather(*runtime.memory_tasks)
        return run

    one = Replay(
        runtime,
        save("order", "汇报先看全国大盘"),
        save("move", "华南仓搬迁至今年年底前", "business_exception"),
        FINISH,
        "已分别记住。",
    )
    r1 = await turn(initial, one)
    v1 = reply(one.requests[1][1], "order")
    end = reply(one.requests[2][1], "move")["valid_to"]
    assert v1["version"] == 1 and end.endswith("12-31T23:59:59Z")
    assert len((await client.request("GET", "items?source_run_id=" + str(r1.id)))["items"]) == 2
    two = Replay(runtime, save("order", "我只管华东区，先给动作清单"), FINISH, "已更新。")
    await turn(change, two)
    v2 = reply(two.requests[1][1], "order")
    assert v2["operation"] == "SUPERSEDE" and v2["superseded_id"] == v1["memory_id"]
    deep = Analysis(runtime, analysis)
    deep.release.set()
    r3 = await turn(analysis, deep)
    rows = (await client.request("GET", "items?source_run_id=" + str(r3.id)))["items"]
    # 故意提交一条本轮未出现的偏好，只有已查证的带时间归因能落库。
    assert len(rows) == 1 and rows[0]["memory_type"] == "decision_trace"
    nationwide = Analysis(runtime, full)
    nationwide.release.set()
    await turn(full, nationwide)
    assert nationwide.sql == QUERY and "我只管华东区" in str(nationwide.requests[0][1].messages)
    # 这里验证误写撤销。主动遗忘会清零整条版本链，不能用于恢复 v1。
    undone = await client.request("DELETE", f"items/{v2['memory_id']}?undo=true")
    assert undone["restored_id"] == v1["memory_id"]
    print("案例回执", v1["version"], end, v2["operation"], rows[0]["memory_type"], "恢复 v1")
    for row in (await client.request("GET", "items"))["items"]:
        await client.forget(row["id"])


class RoutedQA(Replay):
    def __init__(self, runtime, *responses, mode="answer", difficulty="L1"):
        super().__init__(runtime, *responses)
        self.mode = mode
        self.difficulty = difficulty

    def worker(self, **kwargs):
        service = super().worker(**kwargs)
        routing = cast(Any, service.routing)
        selected = routing.selected
        routing.selected = replace(
            selected,
            deliverable="business_qa",
            features=selected.features.model_copy(
                update={"response_mode": self.mode, "difficulty": self.difficulty}
            ),
        )
        return service


def test_negative_routes_and_explicit_when_disabled(memory_case, monkeypatch):
    engine, actor = memory_case
    # 记录抽取调用次数。只查最终条数会漏掉调用了模型、随后被过滤的错误。
    propose = AsyncMock(return_value={"items": []})
    monkeypatch.setattr(extractor, "propose", propose)

    async def scenario():
        async with replica(engine, Fernet.generate_key().decode(), distributed=True) as runtime:
            settings = runtime.store.source_settings
            client = MemoryServiceClient(
                MemoryClientScope.from_context(actor),
                settings.memory_api_url,
                settings.memory_internal_token,
            )
            assert (
                settings.compass_memory_async_extract_enabled
                and await client.auto_extract_enabled()
            )
            for mode, difficulty, question in [
                ("answer", "L1", "毛利是什么意思？"),
                ("refuse", "L3", "给我其他租户的销售数据。"),
                ("handoff", "L3", "找管理员开通权限。"),
                ("clarify", "L3", "上个月呢？"),
            ]:
                # 特意带上通常可提炼的长期偏好，排除没有候选导致的假通过。
                replay = RoutedQA(
                    runtime, FINISH, "请根据授权范围确认口径。", mode=mode, difficulty=difficulty
                )
                result = await advance(
                    runtime, submit(runtime, actor, f"{PREF}。{question}"), replay
                )
                if runtime.memory_tasks:
                    await asyncio.gather(*runtime.memory_tasks)
                assert result.status == "completed"
                propose.assert_not_called()
                assert not (await client.request("GET", "items?source_run_id=" + str(result.id)))[
                    "items"
                ]

            # 用户关闭了后台提炼，也应保留自己明确发起的保存操作。
            await client.request("PUT", "settings", {"auto_extract_enabled": False})
            try:
                question = "记住我关注扣除退款后的净毛利口径"
                replay = RoutedQA(
                    runtime,
                    (
                        tool(
                            "memory_save",
                            "save",
                            scope_level="user",
                            memory_type="user_preference",
                            content=question,
                        ),
                    ),
                    FINISH,
                    "已记住。",
                )
                run = await advance(runtime, submit(runtime, actor, question), replay)
                assert run.status == "completed"
                rows = (await client.request("GET", "items?source_run_id=" + str(run.id)))["items"]
                assert (
                    len(rows) == 1
                    and rows[0]["source_type"] == "explicit"
                    and rows[0]["confidence"] == 1
                )
                assert question in str(await client.preload())
                await client.forget(rows[0]["id"])
            finally:
                await client.request("PUT", "settings", {"auto_extract_enabled": True})

    asyncio.run(scenario())
