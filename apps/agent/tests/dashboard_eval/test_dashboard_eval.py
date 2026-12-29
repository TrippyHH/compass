"""离线可运行的评分器反例、首轮回归和生产隔离检查。"""

import pytest

from .metrics import applied, corrected, grade
from .runner import SKILL, attempt, horizontal
from .samples import BLIND, FEEDBACK, FIRST, STATIC, TEXT_DRAFTS, replay


def test_first_attempts():
    results = horizontal({sample.date: sample.rows() for sample in STATIC})
    text, scripts = results["text"], results["scripts"]
    assert text["count"] == scripts["count"] == 8
    # 有效对照和各类已知首稿偏差必须分别识别，不能只看全组通过率。
    assert [r["accepted"] for r in text["records"]] == [
        True,
        True,
        False,
        False,
        False,
        False,
        False,
        True,
    ]
    assert scripts["first_pass"] == scripts["identity"] == 8
    assert scripts["anchors"] == [24, 24]


def test_independent_oracle():
    rows = STATIC[0].rows()
    draft = replay(rows, TEXT_DRAFTS[0])
    assert grade(rows, draft)["legal"]
    # 只破坏一项证据，验证报告、卡间一致性和与源数据的一致性相互独立。
    draft["report"] = "[[sales:1000]]"
    assert not grade(rows, draft)["anchored"]
    draft["report"] = "[[sales:999]] [[margin:28%]] [[mix:1000]]"
    draft["spec"]["cards"][0]["value"] = 999
    result = grade(rows, draft)
    assert result["anchors"] == (2, 3)
    assert not result["identity"] and not result["legal"]
    draft = replay(rows, TEXT_DRAFTS[0])
    a, b = draft["spec"]["cards"][2]["series"]
    a["value"], b["value"] = b["value"], a["value"]
    assert not grade(rows, draft)["identity"]
    draft = replay(rows, TEXT_DRAFTS[0])
    draft["spec"]["cards"][2]["series"][0]["share"] = 9
    assert not grade(rows, draft)["distribution"]


def test_repeat_denominator():
    assert corrected(
        {"roi": False, "axis": True},
        [{"roi": True, "axis": False}, {"roi": False, "axis": True}],
    ) == (1, 2)
    with pytest.raises(ValueError):
        corrected({"roi": True}, [{"roi": True}])
    with pytest.raises(ValueError):
        corrected({"roi": False}, [])


def test_recipe_checks_observed_values():
    rows = BLIND[0].rows()
    rules = {"net_roi": True, "dual_axis": True, "exclude_test": True}
    bundle, checked = attempt(rows, rules=rules)
    assert checked["accepted"] and applied(rows, bundle) == rules
    # 保留原校验回执和卡片类型，替换坐标值、净 ROI 与过滤行后应逐项扣分。
    for card in bundle["spec"]["cards"]:
        if card["type"] == "dual_axis_combo":
            card["series"][0]["value"] += 1
        elif card["metric"] == "net_roi":
            card["value"] += 1
    bundle["datasets"]["retail"].append(rows[-1])
    assert not any(applied(rows, bundle).values())


def test_fixture_isolation():
    markers = ["dashboard_eval", FEEDBACK, *(s.date for s in (*STATIC, FIRST, *BLIND))]
    for folder in (SKILL, SKILL.parents[2] / "dashboards"):
        for file in folder.rglob("*.py"):
            code = file.read_text(encoding="utf8")
            assert not any(marker in code for marker in markers), file
