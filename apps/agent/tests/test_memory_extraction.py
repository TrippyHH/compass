import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from compass_agent.goal import ledger
from compass_agent.memory import extractor
from compass_agent.memory.client import MemoryUnavailable
from compass_agent.settings import Settings

from tests.test_goal import bind, operation
from tests.test_tool_results import store as store
from tests.test_tool_results import turn

PREF = "以后汇报先列动作清单"
ALIAS = "以后将华东区统一称作一区"
TRACE = "十月毛利下降主要来自退款增长"
EVENT = extractor.Event(
    uuid4(),
    uuid4(),
    datetime.now(UTC),
    uuid4(),
    1,
    "data_analysis",
    PREF + "。" + ALIAS + "。这次看华东区。",
    TRACE + "。毛利下降主要来自退款增长。",
    ("q1",),
)
SETTINGS = Settings()


def candidate(kind, content, **extra):
    return {"memory_type": kind, "content": content, "confidence": 0.85, **extra}


def selected(event, items):
    return list(extractor.candidates(event, {"items": items}, SETTINGS))


@pytest.mark.parametrize(
    ("mode", "task", "eligible"),
    [
        ("answer", "business_qa", False),
        ("refuse", "data_analysis", False),
        ("handoff", "data_analysis", False),
        ("clarify", "existing", False),
        ("answer", "business_report", True),
        ("answer", "data_analysis", True),
        ("answer", "dashboard", True),
        ("answer", "existing", True),
    ],
)
def test_routes(mode, task, eligible):
    assert extractor.eligible(mode, task, "L1" if task == "business_qa" else "L3") == eligible


def test_evidence_and_quota():
    good = candidate("decision_trace", TRACE, evidence_id="q1")
    noise = [
        candidate(kind, PREF)
        for kind in ("action_tracking", "analytical_heuristic", "business_exception")
    ]
    assert not selected(
        EVENT,
        [
            *noise,
            {**good, "evidence_id": "forged"},
            {**good, "content": TRACE[2:]},
            {**good, "confidence": 0.84},
            {**good, "content": "去年十月来自折扣"},
            candidate("user_preference", "这次看华东区"),
        ],
    )
    items = [candidate("entity_alias", ALIAS), candidate("user_preference", PREF), good, good]
    assert [i.content for i in selected(EVENT, items)] == [ALIAS, TRACE]
    assert [i.content for i in selected(replace(EVENT, saved=True), items)] == [TRACE]
    assert [i.content for i in selected(replace(EVENT, deliverable="business_report"), items)] == [
        PREF,
        TRACE,
    ]
    for task in ("existing", "dashboard"):
        assert [i.content for i in selected(replace(EVENT, deliverable=task), items)] == [ALIAS]
    assert not selected(replace(EVENT, evidence=()), [good])


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_retry_and_failure_isolation(monkeypatch, caplog):
    propose = AsyncMock(return_value={"items": [candidate("user_preference", PREF)]})
    monkeypatch.setattr(extractor, "propose", propose)
    runtime = SimpleNamespace(
        store=SimpleNamespace(source_settings=SETTINGS),
        memory_tasks=set(),
        access=SimpleNamespace(check=AsyncMock()),
    )
    client = SimpleNamespace(
        scope=SimpleNamespace(tenant="sample"),
        auto_extract_enabled=AsyncMock(return_value=False),
        save=AsyncMock(side_effect=MemoryUnavailable("不可记录的错误详情")),
    )
    await extractor.background(runtime, None, None, client, EVENT)
    propose.assert_not_called()
    client.auto_extract_enabled.return_value = True
    extractor.dispatch(runtime, None, None, client, EVENT)
    await asyncio.gather(*runtime.memory_tasks)
    assert client.save.await_count == 4
    assert len({c.kwargs["idempotency_key"] for c in client.save.await_args_list}) == 1
    assert "memory.write.unavailable" in caplog.text and "不可记录的错误详情" not in caplog.text
    client.save = AsyncMock(side_effect=[MemoryUnavailable(), {"operation": "ADD"}])
    await extractor.background(runtime, None, None, client, EVENT)
    assert client.save.await_count == 2
    client.auto_extract_enabled.side_effect = MemoryUnavailable()
    await extractor.background(runtime, None, None, client, EVENT)
    assert propose.await_count == 2


@pytest.mark.anyio
async def test_goal_commit_binds_last_verified_round(store, monkeypatch):
    sid = uuid4()
    propose = AsyncMock(return_value={"items": [candidate("user_preference", PREF)]})
    monkeypatch.setattr(extractor, "propose", propose)
    runtime = SimpleNamespace(store=store, access=SimpleNamespace(check=AsyncMock()))
    client = SimpleNamespace(
        scope=SimpleNamespace(tenant="test"),
        auto_extract_enabled=AsyncMock(return_value=True),
        save=AsyncMock(),
    )
    with turn(store, sid) as (ctx, journal):
        gid = bind(store, ctx, journal)
        event = replace(EVENT, goal_id=gid, run_id=ctx.run_id, session_id=sid)
        await extractor.extract(runtime, None, ctx.trusted, client, event)
        propose.assert_not_called()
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
        operation(
            ctx,
            journal,
            "record",
            op="record",
            items=[
                {
                    "type": "conclusion",
                    "key": "sales",
                    "title": "销售合计",
                    "factKey": "total",
                    "value": "18",
                    "acceptanceIds": ["a1", "a2"],
                    "evidenceIds": [saved[0]],
                }
            ],
        )
        assert operation(ctx, journal, "finish", op="complete", expectedRevision=1)["accepted"]
        await extractor.extract(runtime, None, ctx.trusted, client, replace(event, run_id=uuid4()))
        propose.assert_not_called()
        await extractor.extract(runtime, None, ctx.trusted, client, event)
        assert client.save.await_count == 1
        assert client.save.await_args.kwargs["source_type"] == "implicit_goal"
