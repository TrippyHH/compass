"""评分器的反例从外部改变回执，确保缺项、越权、顺序错误和数值偏差会扣分。"""

from collections import Counter
from copy import deepcopy

import pytest

from .analysis import margin, month
from .delivery import export, validate
from .metrics import score, summarize
from .runner import check, evaluate, read


@pytest.fixture(scope="module")
def execution(tmp_path_factory):
    return evaluate(tmp_path_factory.mktemp("skill_eval"), read("retail.json"))


def test_coverage_and_ablation(execution):
    cases = read("dataset.json")
    assert len({c["id"] for c in cases}) == 12
    assert Counter(c["group"] for c in cases) == {
        "neg_lookup": 2,
        "single_driver": 2,
        "multi_offset": 3,
        "simpsons_mix": 3,
        "spurious_and_restricted": 2,
    }
    assert all(check(execution).values())
    for r in execution["v2"]["records"]:
        assert not r["missed"]
        if not r["positive"]:
            assert "load_skill" not in r["tools"]
        else:
            assert len(r["trace"]["readRefs"]) == 1
            assert r["trace"]["layerTokens"][1:] == [r["l2"], r["l3"]]


def test_manual_and_follow_up(execution):
    records = {r["id"]: r for r in execution["v2"]["records"]}
    assert records["CA-10"]["trace"]["triggerMode"] == "slash_manual"
    assert records["CA-10"]["tools"].count("load_skill") == 1
    assert records["CA-07"]["tools"][:2] == ["query_metric", "load_skill"]
    assert "成本" in records["CA-12"]["answer"]["unverified"]
    assert "unit0" not in records["CA-12"]["answer"]


def test_grader_catches_tampered_evidence(execution):
    rows = deepcopy(execution["v2"]["records"])
    cases = read("dataset.json")
    i = next(i for i, r in enumerate(rows) if r["id"] == "CA-08")
    row = rows[i]
    row["answer"]["mix"] *= -1
    row["excluded"] = []
    row["steps"].append(row["steps"][1])
    result = score(cases[i], row)
    assert result["missed"] == ["mix"]
    assert not result["rejection"] and not result["integrity"]
    assert not result["compliant"] and result["redundant"] == 1
    rows[0]["l2"] = 1
    assert summarize(cases, rows)["metrics"]["false_positive"] == 0.5
    rows[i]["steps"] = ["verify", *row["steps"][:-2]]
    assert not score(cases[i], rows[i])["compliant"]


def test_kitagawa_and_late_data():
    data = read("retail.json")
    assert month("截至 2025-09-29，核对 11 月活动。") == 9
    assert data["count"] == 102606
    for m in (8, 11):
        result = margin(data, m)
        assert result["after"] - result["before"] == pytest.approx(result["rate"] + result["mix"])
    data["margin"][0]["cost"] += 1
    with pytest.raises(ValueError, match="会计分录"):
        margin(data, 8)


def test_integrity_checks_raw_content(tmp_path):
    facts = margin(read("retail.json"), 8)
    digests = export(tmp_path, facts)
    assert validate(tmp_path, digests, facts)
    (tmp_path / "snapshot.json").write_bytes(b"{}")
    assert not validate(tmp_path, digests, facts)


def test_production_isolation():
    from pathlib import Path

    root = Path(__file__).parents[2] / "src" / "compass_agent"
    markers = [
        "skill_eval",
        *[c["id"] for c in read("dataset.json")],
        "2025-09-28",
        "2025-08-01",
        "PRICE_2025_SOFTSHELL",
        "429821.85",
    ]
    for folder in (root / "skills", root / "prompts" / "skills"):
        for file in folder.rglob("*"):
            if file.is_file() and file.suffix in (".md", ".py"):
                text = file.read_text(encoding="utf8")
                assert not any(marker in text for marker in markers), file
