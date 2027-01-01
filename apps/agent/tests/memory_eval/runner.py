"""显式运行的成对链路实验。冻结模型动作，既不生成自然回答，也不拿回放计算盲评分。"""

import asyncio
import json
import os
from pathlib import Path
from xml.etree import ElementTree as XML

from compass_agent.context_ops.entities import DecisionSummary
from compass_agent.context_runtime import memory_provider
from compass_agent.data_connections.connections import DataConnections
from compass_agent.documents import embeddings
from compass_agent.memory.client import MemoryClientScope
from compass_agent.promptops.starter_catalog import starter_cards
from compass_agent.schemas import DataConnectionSave
from cryptography.fernet import Fernet
from psycopg.conninfo import conninfo_to_dict
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.test_database_tools_integration import targets as targets
from tests.test_l27_acceptance_integration import Replay, advance, replica, tool
from tests.test_l28_runtime_integration import FINISH, reply
from tests.test_l32_integration import memory_case as memory_case
from tests.test_l32_integration import submit

from .fixtures import CASES, seeded
from .retail import CHANNEL_SQL, baseline, load_binding
from .vectors import QUERIES

EXPECT = {
    "C03": "M07",
    "C04": "M05",
    "C05a": "M02",
    "C05b": "M11",
    "C06": "M09",
    "C07": "M14",
    "C10": "M10-v2",
}
SOURCE = {"C04", "C10"}
LEDGER = {"C01", "C02", "C04", "C05a", "C06", "C07", "C09a"}


def connect_ledger(runtime, actor):
    # 仅将本机已授权的只读连接绑定到本次临时库，随机密钥随夹具销毁。
    info = conninfo_to_dict(load_binding().dsn.get_secret_value())
    settings = runtime.settings
    settings.compass_data_allowed_endpoints = f"{info['host']}:{info['port']}"
    DataConnections(runtime.store.engine, settings).save_connection(
        actor.scope,
        DataConnectionSave.model_validate(
            dict(
                name="原账核验",
                engine="postgresql",
                host=info["host"],
                port=int(str(info["port"])),
                database_name=info["dbname"],
                role=info["user"],
                password=info["password"],
                sslmode=info.get("sslmode", "disable"),
                revision=0,
            )
        ),
        None,
    )


def ledger(case):
    # 与逐笔按月汇总的基线对账。为避免连接明细相乘，每条分录只进入聚合一次。
    east = case not in {"C02", "C05a", "C06"}
    return (
        "WITH split AS (" + CHANNEL_SQL + ") SELECT month,channel_code,"
        "sum(CASE WHEN entry LIKE 'revenue:%' THEN cents ELSE 0 END) AS revenue,"
        "sum(CASE WHEN entry LIKE 'cost:%' THEN cents ELSE 0 END) AS cost,"
        "sum(CASE WHEN entry='revenue:RETURN_ACCEPTED' THEN cents ELSE 0 END) AS returned "
        "FROM split " + ("WHERE region_id=1 " if east else "") + "GROUP BY 1,2 ORDER BY 1,2"
    )


def receipt(replay, key):
    for _, request, _ in replay.requests:
        if any(m.tool_call_id == key for m in request.messages):
            return reply(request, key)
    raise AssertionError(key)


class Scenario(Replay):
    case: str
    target: str | None

    def worker(self, **kwargs):
        return super().worker(scene="SC-38" if self.case == "C09b" else "SC-01")

    async def run(self, prepared, request, **kwargs):
        # 详情必须使用刚才那次检索返回的 ID，防止预知夹具主键掩盖漏召回。
        if self.results[0] == "详情":
            data = reply(request, "search")
            nodes = XML.fromstring(data["xml"]).findall(".//record")
            row = next(r for r in nodes if r.get("id") == self.target)
            self.results[0] = (tool("memory_get", "detail", memory_id=row.attrib["id"]),)
        return await super().run(prepared, request, **kwargs)


def scripted(runtime, case, enabled, ids):
    actions = []
    target = EXPECT.get(case)
    if enabled and case in QUERIES:
        args: dict = {"query": QUERIES[case]}
        if target:
            args["memory_types"] = [CASES["seeds"][target]["memory_type"]]
        if case == "C05b":
            args["as_of"] = "2025-09-15"
        actions.append((tool("memory_search", "search", **args),))
        if case in SOURCE:
            actions.append("详情")
    if case in LEDGER:
        actions.append((tool("database_query", "ledger", sql=ledger(case)),))
    replay = Scenario(runtime, *actions, FINISH, "受控链路核验结束。")
    replay.case = case
    replay.target = ids.get(target)
    return replay


async def read_trace(engine, identifier):
    for _ in range(30):
        with Session(engine) as tx:
            rows = tx.scalars(
                select(DecisionSummary.decisions_json).where(DecisionSummary.run_id == identifier)
            ).all()
            records = [r["memoryTrace"] for r in rows if isinstance(r, dict) and "memoryTrace" in r]
        if records:
            # 续写帧不会再次预加载。汇总同一 Run 内各帧证据，不能用最后一帧的零值覆盖首帧。
            return dict(
                preload=max((r["preload"] for r in records), key=lambda r: r["tokens"]),
                calls={k: v for r in records for k, v in r["calls"].items()},
            )
        await asyncio.sleep(0.05)
    raise AssertionError("缺少后端记录")


async def check(engine, run, case, enabled, replay, ids, reference):
    assert run.status == "completed" and not replay.results, (run.status, run.reason_code)
    requests = [req for _, req, _ in replay.requests]
    messages = "\n".join(m.content or "" for req in requests for m in req.messages)
    assert not any(
        s in messages
        for s in (
            "rrf_score",
            "final_score",
            "cosine_distance",
            "memoryTrace",
            "user_b 私有草稿",
            "tenant_b 独立业务数据",
            ids["M12"],
            ids["M13"],
        )
    )
    active = enabled and case != "C09b"
    assert ("<memory_context " in messages) == active
    assert ("先回答当前问题。" in messages) == active
    names = {entry.function.name for entry in requests[0].tools}
    assert ({"memory_search", "memory_get"} & names) == (
        {"memory_search", "memory_get"} if active else set()
    )
    record = {
        "case": case,
        "enabled": enabled,
        "run": str(run.id),
        "session": str(run.session_id),
        "requests": len(requests),
        "extension": "先回答当前问题。" in messages,
    }
    if case in LEDGER:
        result = receipt(replay, "ledger")
        assert result.get("resultId"), (result.get("code"), result.get("status"))
        data = reference["national" if case in {"C02", "C05a", "C06"} else "east"]
        for month in data:
            rows = [r for r in result["rows"] if r[0] == month]
            assert sum(int(r[2]) for r in rows) == data[month]["net_revenue_cent"]
            assert sum(int(r[3]) for r in rows) == data[month]["net_cost_cent"]
        record["ledger"] = result["resultId"]
    if not enabled:
        return record
    trace = await read_trace(engine, run.id)
    record["tokens"] = trace["preload"]["tokens"]
    assert record["tokens"] <= 2000 and bool(record["tokens"]) == active
    if active:
        for k in ("M01", "M02", "M03", "M15"):
            assert ids[k] in messages
    if case in QUERIES:
        payload = receipt(replay, "search")
        assert "xml" in payload, (payload.get("status"), payload.get("code"), list(payload))
        records = XML.fromstring(payload["xml"]).findall(".//record")
        keys = [k for node in records for k, v in ids.items() if v == node.get("id")]
        record["hits"] = keys
        assert "M10-v1" not in keys and ("M11" in keys) == (case == "C05b")
        if case in EXPECT:
            assert EXPECT[case] in keys
        calls = list(trace["calls"].values())
        search = next(c for c in calls if c["path"] == "search")
        record["reason"] = search["degraded_reason"]
        if case == "C10":
            assert record["reason"] == "embedding_timeout"
        else:
            assert not record["reason"]
        if case in SOURCE:
            xml = receipt(replay, "detail")["xml"]
            if case == "C04":
                assert (
                    "run-l33-east-nov" in xml and CASES["seeds"]["M05"]["evidence_snippet"] in xml
                )
            else:
                assert ids["M10-v1"] in xml and "superseded" in xml and "满 99 减 20" in xml
            assert any(c["path"] == "get" for c in calls)
    else:
        assert not trace["calls"]
    return record


def test_paired_runs(memory_case, monkeypatch):
    engine, actor = memory_case
    folder = Path(os.environ["MEMORY_EVAL_DIR"])
    vectors = json.loads((folder / "vectors.json").read_text(encoding="utf8"))
    monkeypatch.setattr(memory_provider, "recent_prompts", lambda *_: CASES["recent"])
    original = memory_provider.MemoryContextProvider.load

    async def fixed_day(self, question, *, day=None):
        # 与专用 Memory 进程的读取时钟对齐，避免把本机日期标成评测参考日。
        return await original(self, question, day="2025-12-01" if day else None)

    monkeypatch.setattr(memory_provider.MemoryContextProvider, "load", fixed_day)
    reference = baseline()
    with Session(engine) as tx:
        cards = starter_cards(tx, actor)
        wanted = {CASES["questions"][k] for k in ("C02", "C03", "C10", "C09b")}
        assert wanted <= {
            s.question for g in cards.analysis for s in g.suggestions if not s.constraints
        }

    async def scenario(ids):
        async def embed(engine, settings, texts):
            if case == "C10":
                await asyncio.sleep(1)
            return [vectors["queries"][text] for text in texts]

        monkeypatch.setattr(embeddings, "embed", embed)
        async with replica(engine, Fernet.generate_key().decode(), distributed=True) as runtime:
            connect_ledger(runtime, actor)
            settings = runtime.store.source_settings
            settings.compass_memory_async_extract_enabled = False
            output = []
            for case, question in CASES["questions"].items():
                if os.getenv("MEMORY_EVAL_CASE") and case != os.environ["MEMORY_EVAL_CASE"]:
                    continue
                for enabled in (False, True):
                    print(case, enabled, flush=True)
                    settings.memory_api_url = os.environ["MEMORY_API_URL"] if enabled else ""
                    replay = scripted(runtime, case, enabled, ids)
                    run = await advance(runtime, submit(runtime, actor, question), replay)
                    output.append(await check(engine, run, case, enabled, replay, ids, reference))
                    (folder / "pairs.json").write_text(
                        json.dumps(output, ensure_ascii=False, indent=2), encoding="utf8"
                    )

    with seeded(MemoryClientScope.from_context(actor), vectors["docs"]) as ids:
        asyncio.run(scenario(ids))
