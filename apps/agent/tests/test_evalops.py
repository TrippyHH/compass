"""EvalOps records facts without changing request, model or tool contracts."""

import base64
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from compass_agent.evalops.capture import (
    GOAL_PREFIX,
    attach_queries,
    batch_receipt,
    note_query,
    query_facts,
    remember_metric,
    remember_resolution,
    submission,
)
from compass_agent.evalops.decisions import (
    action,
    before_decision,
    business_period,
    decisions,
    order_events,
)
from compass_agent.evalops.projection import features_for, nulls, reasons
from compass_agent.evalops.reader import question_for
from compass_agent.evalops.scenarios import classify_scenarios


def encoded(**updates):
    data = {
        "entry": "new_chat",
        "input_mode": "manual_goal",
        "goal_prefix": GOAL_PREFIX,
        "prefill_ids": ["b"],
        "skill_sources_known": True,
        "device_type": "desktop",
        **updates,
    }
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "a",
        "非法",
        "a" * 4097,
        encoded(tenant_name="\x00"),
        encoded(departments=["sales"]),
        encoded(device_type="watch"),
        encoded(goal_prefix="新增前缀"),
        encoded(question="覆盖原文"),
        encoded(actor_user_id=str(uuid4())),
        encoded(entry="other", skill_sources_known=1),
    ],
)
def test_invalid_optional_metadata_is_ignored(raw):
    assert submission(raw) is None


def test_original_goal_text_and_selected_skills_have_independent_provenance():
    facts = submission(encoded())
    assert facts
    command = {
        "question": GOAL_PREFIX * 2 + "请保留第二行\n  和缩进。 ",
        "constraints": {"toolSelection": {"skillIds": ["a", "b"]}},
    }
    assert question_for(command, facts) == GOAL_PREFIX + "请保留第二行\n  和缩进。 "
    assert question_for(command, {}) is None
    assert question_for({"question": "缺前缀"}, facts) is None
    assert question_for(command, {"input_mode": "chat"}) == command["question"]
    assert question_for({"question": "   "}, {}) is None
    features = features_for(command, facts, {})
    assert features["skill_selection"] == "mixed"
    assert features["skills"]
    assert [s["source"] for s in features["skills"]] == ["manual", "prefill"]
    legacy = features_for(command, {}, {})
    assert legacy["skill_selection"] is None and legacy["skills"] and len(legacy["skills"]) == 2
    assert legacy["departments"] is None
    assert features_for({}, {}, {})["skill_selection"] is None


def test_explicit_submission_and_missing_selection_are_distinct():
    facts = submission(
        encoded(
            input_mode="chat",
            goal_prefix=None,
            prefill_ids=[],
            departments=[{"id": "d", "name": "销售"}, {"id": "e", "name": "运营"}],
        )
    )
    assert facts
    new = features_for({}, facts, {})
    assert new["departments"] == facts["departments"]
    assert new["input_mode"] == "chat"
    assert new["skills"] == [] and new["skill_selection"] == "none"
    empty = features_for({"constraints": {"toolSelection": {"skillIds": []}}}, {}, {})
    assert empty["skills"] == [] and empty["skill_selection"] == "none"
    absent = features_for({}, {}, {})
    assert absent["skills"] is absent["skill_selection"] is absent["departments"] is None
    assert absent["input_mode"] is None
    other = submission(encoded(input_mode="other", goal_prefix=None, departments=[]))
    assert other and other["input_mode"] == "other" and other["departments"] == []


def test_prefill_survives_id_normalization_without_turning_missing_origins_into_manual():
    command = {"constraints": {"toolSelection": {"skillIds": ["builtin:first", "builtin:last"]}}}
    facts = {"prefill_ids": ["first"], "skill_sources_known": True}
    mixed = features_for(command, facts, {})
    assert mixed["skill_selection"] == "mixed"
    assert mixed["skills"]
    assert [v["source"] for v in mixed["skills"]] == ["prefill", "manual"]
    for ids, expected in [([], "manual"), (["first", "last"], "prefill"), (["missing"], None)]:
        features = features_for(command, {**facts, "prefill_ids": ids}, {})
        assert features["skill_selection"] == expected
    assert (
        features_for(command, {**facts, "skill_sources_known": False}, {})["skill_selection"]
        is None
    )
    broken = {"constraints": {"toolSelection": {"skillIds": ["builtin:first", None]}}}
    incomplete = features_for(broken, facts, {})
    assert incomplete["skills"] is None and incomplete["skill_selection"] is None


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("上周销售额是多少？", ["lookup"]),
        ("对比上周和上上周的支付 GMV。", ["comparison"]),
        ("华东区这周为什么下滑了？", ["diagnosis"]),
        ("按确认收入对一下门店上周的账。", ["reconciliation"]),
        ("支付 GMV 和确认收入差在哪？", ["definition"]),
        ("帮我写一份华东区周报。", ["report"]),
        ("给我做一个能按渠道筛选的经营看板。", ["board_create"]),
        ("帮我解释这个看板里的退款趋势。", ["board_read"]),
        ("查看上周创建的看板。", ["board_read"]),
        ("如何创建一个经营看板？", ["other"]),
        ("怎么设置每日更新？", ["other"]),
        ("生成看板并写周报，再生成看板。", ["board_create", "report"]),
        ("写月报和创建看板。", ["report", "board_create"]),
        ("不要生成看板，只要对比销售趋势。", ["comparison"]),
        ("不是要生成周报，而是新建一个看板", ["board_create"]),
        ("无需解释口径，查询本月退款额", ["lookup"]),
        ("不要创建看板。", None),
        ("不用写报告并创建看板。", None),
        ("要不要生成报告？", None),
        ("继续。", None),
        ("这个呢？", None),
        ("那上个月呢？", None),
    ],
)
def test_scenarios_are_ordered_and_unknown_is_available_for_manual_review(question, expected):
    assert classify_scenarios(question, None) == (expected, "question" if expected else None)


def test_scenario_origins_require_an_explicit_measure_or_contextual_target():
    checks = [{"origin": "question", "subject": "净留存"}]
    assert classify_scenarios("今天净留存是多少？", checks) == (["lookup"], "question")
    assert classify_scenarios("那上个月呢？", checks) == (None, None)
    checks[0]["origin"] = "context"
    assert classify_scenarios("那上个月呢？", checks) == (["lookup"], "context")


def test_missing_reasons_distinguish_an_inconclusive_assessment_from_absent_collection():
    data = {
        "features": features_for({}, {}, {}),
        "queries": None,
        "before": None,
        "outcome": {"delivery": "delivered"},
    }
    missing = reasons(data)
    assert set(missing) == set(nulls(data))
    assert missing["/features/departments"] == "not_collected"
    assert missing["/features/metric_checks"] == "not_collected"
    assert missing["/features/scenarios"] == "unknown"
    data["features"]["metric_checks"] = [{"metric_exists": True, "executable": None}]
    missing = reasons(data)
    assert set(missing) == set(nulls(data))
    assert missing["/features/mentions_metric"] == "unknown"
    assert missing["/features/metric_checks/0/executable"] == "unknown"


def test_isolated_physical_attempt_and_bounded_private_receipts():
    attempt = SimpleNamespace(id=uuid4(), receipt={"actionId": "old"})
    other = SimpleNamespace(id=uuid4(), receipt={})
    token = query_facts.set((attempt.id, []))
    try:
        for _ in range(10):
            note_query("sql", "allowed", window={"start": "2026-02-01", "end": "secret"})
        attach_queries(other)
        attach_queries(attempt)
    finally:
        query_facts.reset(token)
    assert other.receipt == {} and attempt.receipt["actionId"] == "old"
    assert len(attempt.receipt["businessQueries"]) == 8
    assert "secret" not in str(attempt.receipt)
    note_query("sql", "denied")
    assert query_facts.get() is None


def test_metric_candidates_are_separate_from_executed_criteria_and_model_observations():
    journal = SimpleNamespace()
    call_id, sid = "test", uuid4()
    execution = SimpleNamespace(step_id=sid, call_id=call_id)
    step = SimpleNamespace(id=sid, tool_calls=[SimpleNamespace(id=call_id)])
    metric = {
        "asset_id": "a",
        "version_id": "v5",
        "name": "收入",
        "executable": False,
        "summary": "仅有定义",
    }
    remember_resolution(journal, execution, "收入", {"options": [metric]}, metric)
    [seen] = batch_receipt(journal, step, [object()])["semanticFacts"]
    assert seen["defined"] and seen["executable"] is False
    assert seen["prior"] == {"id": "a", "version": "v5", "name": "收入"}
    assert batch_receipt(journal, step, [object()]) == {}
    started = datetime.now(UTC).isoformat()
    remember_metric(journal, execution, [], started)
    payload = {"metric": metric, "resultId": "ref", "rows": [["private"]]}
    result = SimpleNamespace(reason_code=None, payload=payload)
    receipt = batch_receipt(journal, step, [result])
    assert receipt["semanticFacts"][0]["receipt"] == "ref"
    assert "private" not in str(receipt) and "semanticFacts" not in result.payload
    remember_metric(journal, execution, [], started)
    assert batch_receipt(journal, step, [object()]) == {}
    remember_resolution(journal, execution, "a" * 17000, {"metric": metric}, None)
    assert batch_receipt(journal, step, [object()]) == {}


def test_dispatch_order_not_receipt_order_and_exclusive_end_date():
    run, step = uuid4(), uuid4()
    start = "2026-04-01T00:00:00+08:00"
    stop = "2026-04-01T00:00:01+08:00"
    late = "2026-04-01T00:00:02+08:00"
    record = {
        "receipt": "late_receipt",
        "dispatches": [
            {"authorization": "allowed", "at": start, "start": "2026-02-01", "end": "2026-03-01"},
            {"authorization": "allowed", "at": late},
            {"authorization": "denied", "at": late},
        ],
    }
    events = [
        action("cancel", run, None, stop),
        {**action("query", run, step, start), "record": record},
    ]
    queries = order_events(events, "Asia/Shanghai")
    assert events[0]["type"] == "query" and events[1]["seq"] == 2
    assert [q["after_stop"] for q in queries] == [False, True, None]
    assert queries[0]["period"]["to"] == "2026-02-28"
    assert queries[2]["dispatched_at"] is None
    assert business_period({"start": "2026-02-31", "end": "2026-03-01"}, "UTC") is None


def test_first_visible_offer_stays_ambiguous_after_owner_chooses():
    at = datetime.now(UTC)
    private = {
        "kind": "semantic_choice",
        "args": {"mention": "销售额"},
        "options": [
            {"id": "order", "version": 3, "name": "订单额"},
            {"id": "pay", "version": 5, "name": "实收额"},
        ],
        "choiceId": "pay",
    }
    wait = SimpleNamespace(
        run_id=uuid4(),
        step_id=uuid4(),
        private_proposal=b"value",
        created_at=at,
        decided_at=at,
        status="approved",
    )
    store = SimpleNamespace(private=SimpleNamespace(open=lambda *_: private))
    events, offers = decisions([wait], store)
    assert [x["type"] for x in events] == ["ask", "choose"]
    assert events[1]["metric"]["id"] == "pay"
    features = {}
    before = before_decision(None, offers, features, "上周销售额？")
    assert before and before["visible_metric_count"] == 2 and before["prior_metric"] is None
    assert features["mentions_metric"] and features["metric_checks"][0]["ambiguous"]
    assert features["metric_checks"][0]["definition_count"] is None


def test_only_trusted_dictionary_selection_can_supply_metric_facts():
    at = datetime.now(UTC)
    payload = {
        "source": "publishedSemanticRegistry",
        "authorized_resolution": {
            "status": "unavailable_binding",
            "mention": "实收",
            "metric": {"asset_id": "a", "version": 1, "name": "实收", "summary": "已付款"},
        },
    }
    selected = {"decision": "selected", "kind": "conversation", "trust": "actor"}
    frame = {
        "input": {"request": {"messages": [{"role": "user", "content": json.dumps(payload)}]}},
        "receipt": {
            "selections": [selected],
            "semantic": {"status": "unavailable_binding"},
            "memoryPreload": {"status": "loaded", "sections": {"recent_user_focus": {"count": 1}}},
        },
    }
    features = {}
    empty = before_decision((at, frame), [], features, "实收")
    assert empty and empty["visible_metrics"] is None and features == {}
    selected.update(kind="metric", trust="dictionary")
    facts = before_decision((at, frame), [], features, "实收")
    assert facts and facts["visible_metric_count"] == 1 and facts["memory_injected"] is False
    assert facts["has_prior_confirmation"] is False
    assert features["metric_checks"][0]["definition_exists"] is True
    assert features["metric_checks"][0]["executable"] is False


def test_incomplete_snapshot_and_unrelated_confirmation_are_not_counted(monkeypatch):
    from compass_agent.evalops import decisions as module

    payload = {
        "items": [{"asset_id": "a", "version": 1, "name": "支付 GMV"}],
        "authorized_resolution": {
            "status": "needs_clarification",
            "option_count": 3,
            "candidate_ids": ["a", "b", "c"],
            "mention": "GMV",
        },
        "owner_confirmed_meanings": [{"mention": "进货", "definition": "进货件数"}],
    }
    monkeypatch.setattr(module, "registry_data", lambda frame: payload)
    frame = (datetime.now(UTC), {"receipt": {}})
    facts = before_decision(frame, [], {}, "GMV")
    assert facts and facts["visible_metrics"] is None and facts["visible_metric_count"] is None
    assert facts["has_prior_confirmation"] is False and facts["prior_metric"] is None
    payload["authorized_resolution"]["candidate_ids"] = ["a"]
    trimmed = before_decision(frame, [], {}, "GMV")
    assert trimmed and trimmed["visible_metric_count"] is None


def test_canceled_http_read_holds_capacity_until_its_database_operation_finishes():
    import asyncio
    from threading import Event

    from compass_agent.evalops.reader import read
    from compass_agent.models.errors import ModelError

    started, release = Event(), Event()

    def occupy():
        started.set()
        release.wait(3)

    async def scenario():
        first = asyncio.create_task(read(occupy))
        assert await asyncio.to_thread(started.wait, 2)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        started.clear()
        second = asyncio.create_task(read(occupy))
        assert await asyncio.to_thread(started.wait, 2)
        try:
            with pytest.raises(ModelError) as busy:
                await read(lambda: None)
            assert busy.value.status == 503
        finally:
            release.set()
            await second
        assert await read(lambda: 42) == 42

    asyncio.run(scenario())
