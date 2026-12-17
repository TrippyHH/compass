"""P0 target extraction reuses the accepted context and does not affect model input."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from compass_agent.evalops.capture import GOAL_PREFIX, remember_targets
from compass_agent.evalops.decisions import before_decision, decision_frame

AT = datetime.now(UTC)


def metric(key, name, executable=True, aliases=()):
    return {
        "asset_id": key,
        "name": name,
        "version": 2,
        "matched_terms": list(aliases),
        "summary": "已发布",
        "executable": executable,
    }


def lookup(question, resolution, *, targets=(), items=(), requested=(), previous=None, read=True):
    content = {
        "source": "publishedSemanticRegistry",
        "authorized_resolution": resolution,
        "items": list(items),
        "requested_metrics": [{"asset_id": key} for key in requested],
    }
    messages = [{"role": "user", "content": json.dumps(content, ensure_ascii=False)}]
    kept = [{"decision": "selected", "kind": "metric", "trust": "dictionary"}]
    for text in filter(None, [previous, question]):
        messages.append({"role": "user", "content": text})
        kept.append({"decision": "selected", "kind": "conversation", "trust": "actor"})
    frame = {
        "receipt": {"semantic": {"status": resolution["status"]}, "selections": kept},
        "input": {"request": {"messages": messages}},
    }
    before = json.dumps(frame, ensure_ascii=False)
    remember_targets(frame, {"capabilities": {"read": read}, "metric_targets": targets}, question)
    assert before == json.dumps({k: frame[k] for k in ("receipt", "input")}, ensure_ascii=False)
    return frame


def evaluate(question, frame, offers=None):
    features = {}
    before = before_decision((AT, frame) if frame else None, offers or [], features, question)
    return before, features


@pytest.mark.parametrize("question", ["上周支付 GMV 是多少？", "上周支付 ＧＭＶ 是多少？"])
def test_original_alias_and_tagged_nonqueryable_second_metric(question):
    second = "客单价"
    question = question.replace(" 是多少", " 和客单价是多少")
    alias = question[2:].split(" 和")[0]
    one = metric("a", "支付金额", True, ["支付gmv"])
    two = metric("b", second, False)
    resolution = {
        "status": "needs_clarification",
        "candidate_ids": ["a", "b"],
        "option_count": 2,
    }
    targets = [{"term": "支付gmv", "ids": ["a"]}, {"term": second, "ids": ["b"]}]
    frame = lookup(question, resolution, targets=targets, items=[one, two], requested=["a"])
    for private in (True, False):
        if not private:
            del frame["metricLookup"]
        before, out = evaluate(question, frame)
        assert before and before["visible_metric_count"] == 2
        assert out["mentions_metric"] is True and out["metric_terms"] == [alias, second]
        assert [
            (v["metric_exists"], v["executable"], v["ambiguous"]) for v in out["metric_checks"]
        ] == [(True, True, None), (True, False, None)]


def test_negative_requires_complete_visible_directory_and_matching_question():
    question = "上周超级会员贡献率是多少？"
    resolution = {"status": "no_match"}
    for original in [question, GOAL_PREFIX + question]:
        frame = lookup(original, resolution, targets=[])
        before, out = evaluate(question, frame)
        assert before and before["visible_metric_count"] == 0
        assert out["mentions_metric"] and out["metric_terms"] == ["超级会员贡献率"]
        check = out["metric_checks"][0]
        assert check["metric_exists"] is False and check["executable"] is False
        assert check["definition_exists"] is None
    untrusted = lookup(question, resolution, targets=[])
    untrusted["receipt"]["selections"][0].update(kind="conversation", trust="actor")
    for unsupported in (
        None,
        untrusted,
        lookup(question, resolution, targets=[], read=False),
        lookup("之前的另一个问题", resolution, targets=[]),
        lookup(question, resolution),
    ):
        _, out = evaluate(question, unsupported)
        assert out["mentions_metric"] and out["metric_terms"] == ["超级会员贡献率"]
        check = out["metric_checks"][0]
        assert check["metric_exists"] is None and check["executable"] is None


def test_missing_scope_does_not_suppress_clear_original_words_or_infer_other_targets():
    _, out = evaluate("上周支付 gMv 是多少？", None)
    assert out["mentions_metric"] and out["metric_terms"] == ["支付 gMv"]
    assert out["metric_checks"][0]["metric_exists"] is None
    assert out["metric_checks"][0]["executable"] is None
    for unrelated in ("给我做个看板", "写一个函数", "查数", "帮我看看怎么回事？"):
        _, out = evaluate(unrelated, lookup(unrelated, {"status": "no_match"}, targets=[]))
        assert out == {}


def test_elliptical_question_must_reference_the_same_frozen_previous_target():
    question = "那上个月呢？"
    offer = {
        "at": AT,
        "metrics": [{"id": "a", "name": "支付金额", "version": "2"}],
        "subject": "支付gmv",
        "executable": True,
    }
    frame = lookup(question, {"status": "no_match"}, targets=[], previous="本月支付 GMV 呢？")
    _, out = evaluate(question, frame, [offer])
    assert out["mentions_metric"] is False and out["metric_terms"] == []
    assert out["metric_checks"][0]["origin"] == "context"
    other = lookup(question, {"status": "no_match"}, targets=[], previous="本月发货量")
    _, out = evaluate(question, other, [offer])
    assert out["mentions_metric"] is None and out["metric_checks"][0]["origin"] is None


def test_unavailable_binding_ambiguity_and_truncated_candidates():
    question = "上周销售额是多少？"
    one, two = metric("a", "实收", False), metric("b", "应收")
    targets = [{"term": "销售额", "ids": ["a", "b"]}]
    for count in (2, 3):
        resolution = {
            "status": "needs_clarification",
            "mention": "销售额",
            "candidate_ids": ["a", "b"],
            "option_count": count,
        }
        frame = lookup(question, resolution, targets=targets, items=[one, two])
        before, out = evaluate(question, frame)
        check = out["metric_checks"][0]
        assert out["mentions_metric"] is True
        assert before and before["visible_metric_count"] == (2 if count == 2 else None)
        assert check["metric_exists"] is (True if count == 2 else None)
        assert check["executable"] is (True if count == 2 else None)
    for reason in ("query_forbidden", "unavailable_binding"):
        resolution = {"status": reason, "mention": "销售额", "metric": one}
        frame = lookup(question, resolution, targets=[{"term": "销售额", "ids": ["a"]}])
        _, out = evaluate(question, frame)
        check = out["metric_checks"][0]
        assert check["metric_exists"] is True and check["executable"] is False


@pytest.mark.parametrize("targets", [None, [], [{}], [{"ids": [], "term": "x" * 5000}], [1] * 10])
def test_missing_unreadable_or_oversized_optional_data_can_be_dropped(targets):
    frame = {}
    remember_targets(frame, {"capabilities": {"read": True}, "metric_targets": targets}, "x" * 2400)
    assert frame == {}
    remember_targets(frame, {"capabilities": {"read": True}, "metric_targets": targets}, "q")
    assert ("metricLookup" in frame) is (targets == [])


def test_continuation_uses_its_immediate_sealed_prefix_only():
    store = SimpleNamespace(private=SimpleNamespace(open=lambda run, kind, value: value))
    question = "上周超级会员贡献率是多少？"
    status = {"status": "no_match"}
    continued = {
        "input": {"continuationDigest": "n", "request": {"messages": []}},
        "receipt": {"semantic": status},
    }
    source = lookup(question, status, targets=[])

    def step(data):
        return SimpleNamespace(run_id="root", prepared_context=data, created_at=AT)

    def visible(*records):
        chosen = decision_frame([step(record) for record in records], store)
        assert chosen
        before = before_decision(chosen, [], {}, question)
        assert before
        return before["visible_metric_count"]

    assert visible(continued, source) == 0
    blocked = lookup(question, {"status": "unavailable"})
    assert visible(continued, blocked, source) is None
    fresh = {"input": {"request": {"messages": []}}, "receipt": {"semantic": status}}
    assert visible(continued, fresh, source) is None
    assert visible(continued, {}, source) is None


def test_permission_and_binding_are_checked_per_metric():
    question = "对比上周实收金额和订单数"
    receipt = metric("a", "实收金额", False)
    orders = metric("b", "订单数", True)
    resolution = {"status": "query_forbidden", "mention": "实收金额", "metric": receipt}
    targets = [{"term": "实收金额", "ids": ["a"]}, {"term": "订单数", "ids": ["b"]}]
    frame = lookup(question, resolution, targets=targets, requested=["b"], items=[receipt, orders])
    _, out = evaluate(question, frame)
    assert [item["executable"] for item in out["metric_checks"]] == [False, True]


@pytest.mark.parametrize("present", [True, False])
def test_initial_catalog_and_last_observation_are_independent_and_bounded(present):
    question = "支付 GMV 是多少？"
    matched = {
        "status": "unavailable_binding",
        "mention": "支付gmv",
        "metric": metric("a", "支付金额", False),
    }
    term = [{"term": "支付gmv", "ids": ["a"]}]
    initial = lookup(
        question, matched if present else {"status": "no_match"}, targets=term if present else []
    )
    initial["receipt"]["memoryPreload"] = {
        "status": "loaded",
        "sections": {"profile": {"count": 1}},
    }
    other = lookup(
        "不相关的问题",
        {"status": "no_match"} if present else matched,
        targets=[] if present else term,
    )
    forged = lookup(question, {"status": "no_match"}, targets=[])
    forged["receipt"]["selections"][0].update(kind="conversation", trust="actor")
    final = {
        "input": {"request": {"messages": []}},
        "receipt": {"semantic": {"status": "no_match"}, "memoryPreload": {"status": "empty"}},
    }
    opened = []

    def read(_run, _kind, value):
        opened.append(value)
        return value

    store = SimpleNamespace(private=SimpleNamespace(open=read))
    now = AT + timedelta(minutes=3)
    records = [forged, other, initial] + [final] * 100
    steps = [
        SimpleNamespace(run_id="root", prepared_context=r, created_at=now if r is final else AT)
        for r in reversed(records)
    ]
    features = {}
    before = before_decision(decision_frame(steps, store), [], features, question)
    assert before and before["visible_metric_count"] is None
    assert before["visible_metrics"] is None and before["memory_injected"] is False
    assert before["captured_at"] == now.isoformat()
    assert features["metric_checks"][0]["metric_exists"] is present
    assert features["metric_checks"][0]["executable"] is False
    assert len(opened) == 4


def test_only_the_first_matching_catalog_supplies_lookup_facts():
    question = "上周客单价是多少？"
    matched = lookup(
        question,
        {"status": "resolved", "mention": "客单价", "metric": metric("a", "客单价")},
        targets=[{"term": "客单价", "ids": ["a"]}],
    )
    no_match = lookup(question, {"status": "no_match"}, targets=[])
    steps = [
        SimpleNamespace(run_id="root", prepared_context=data, created_at=AT)
        for data in (matched, no_match)
    ]
    store = SimpleNamespace(private=SimpleNamespace(open=lambda run, kind, value: value))
    features = {}
    later = {
        "at": AT,
        "metrics": [{"id": "a", "version": "2", "name": "客单价"}],
        "subject": "客单价",
        "executable": True,
    }
    before = before_decision(decision_frame(steps, store), [later], features, question)
    assert before and before["visible_metric_count"] == 1
    assert features["metric_checks"][0]["metric_exists"] is False
    assert features["metric_checks"][0]["executable"] is False
