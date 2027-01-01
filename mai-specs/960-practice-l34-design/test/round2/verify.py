"""离线复核 L34 第二轮匿名配对、交换顺序、评分与开销。只用标准库，绝不访问模型。"""

import csv
import hashlib
import json
from fractions import Fraction
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent


def read(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_scores(raw):
    # 只允许同一份完整回包提供两边的分数和理由，缺项不能拿另一方向或平均值补齐。
    try:
        result = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(result, dict) or set(result) != {"scores", "reasons"}:
        return None
    points, reasons = result["scores"], result["reasons"]
    if not (
        isinstance(points, list)
        and len(points) == 8
        and all(type(i) is int and 0 <= i <= 5 for i in points)
    ):
        return None
    if not (
        isinstance(reasons, list)
        and len(reasons) == 2
        and all(isinstance(i, str) and i.strip() for i in reasons)
    ):
        return None
    return points[:4], points[4:]


def judge_digest(item, order):
    # 用匿名材料重建发送给评委的完整请求，确认不含开关、轨迹或上一次评分。
    assert set(item) == {"question", "reference", "data", "A", "B"}
    content = {**item, "A": item[order[0]], "B": item[order[1]]}
    text = (ROOT / "rubric.txt").read_text(encoding="utf8").rstrip()

    def wire(data):
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"))

    request = dict(
        model="deepseek-flash",
        messages=[dict(role="system", content=text), dict(role="user", content=wire(content))],
        max_tokens=720,
        temperature=0,
        thinking={"type": "disabled"},
        stream=False,
        response_format={"type": "json_object"},
    )
    return digest(wire(request))


def verify():
    if not __debug__:
        raise RuntimeError("请使用普通模式运行，不能禁用校验")
    plan, deck, assignment = map(read, ("plan.json", "anonymous.json", "assignment.json"))
    runs, ratings, calls = map(read, ("runs.json", "ratings.json", "usage.json"))
    cases = plan["cases"]
    assert list(deck) == list(assignment) == cases and len(set(cases)) == 12
    assert digest(json.dumps(assignment, indent=2)) == plan["assignment_sha256"]
    assert list(assignment.values()).count("A") == 6 and set(assignment.values()) == {"A", "B"}
    assert plan["weights"] == [25, 30, 25, 20]
    assert plan["thresholds"] == dict(mean=4.2, lift=1.2, wins=7, losses=0, control_min_lift=0)
    assert plan["cap"] == dict(requests=120, rmb=5)
    assert len(calls) <= plan["cap"]["requests"]
    assert all(
        c["seq"] == i and c["state"] == "completed" and c["model"] == plan["model"]
        for i, c in enumerate(calls, 1)
    )
    assert all(0 <= c["cached"] <= c["input"] and c["output"] > 0 for c in calls)
    assert all(c["micro"] == 2 * c["input"] + 8 * c["output"] for c in calls)
    micro = sum(c["micro"] for c in calls)
    assert micro <= plan["cap"]["rmb"] * 1_000_000
    notes = read("independent.json")
    assert len(runs) == 24 and set(notes) == set(cases)
    assert all(set(pair) == {"A", "B"} and all(pair.values()) for pair in notes.values())
    assert [r["enabled"] for r in runs] == [False] * 12 + [True] * 12
    used = []
    observed = set()
    for run in runs:
        key, enabled = run["case"], run["enabled"]
        observed.add((key, enabled))
        a_on = assignment[key] == "A"
        slot = "A" if enabled == a_on else "B"
        assert digest(deck[key][slot]) == run["answer_sha256"]
        active = enabled and key != "C09b"
        assert 0 <= run["preload"] <= 2000 and bool(run["preload"]) == active
        assert run["extension"] == active
        assert set(run["read_tools"]).intersection({"memory_get", "memory_search"}) == (
            {"memory_get", "memory_search"} if active else set()
        )
        assert 0 <= run["last_request"] - run["first_request"] <= 3
        name = key + ("_on" if enabled else "_off")
        for number in range(run["first_request"], run["last_request"] + 1):
            assert calls[number - 1]["case"] == name
            used.append(number)
        assert calls[run["last_request"] - 1]["finish"] == "stop"
    assert len(observed) == 24
    assert used == list(range(1, len(used) + 1))
    on = {r["case"]: r["events"] for r in runs if r["enabled"]}
    for name, events in on.items():
        for event in events:
            hits = set(event.get("hits", []))
            assert not hits & {"M12", "M13"}
            if name != "C05b":
                assert "M11" not in hits
    assert on["C03"][0]["ranks"]["M07"] == {"vector": 1}
    assert any(r.get("source_checked") for r in on["C04"])
    assert all(
        r["as_of"] == "2025-09-15" and "M11" in r["hits"]
        for r in on["C05b"]
        if r["tool"].startswith("memory_")
    )
    assert {r["tool"] for r in on["C05b"]} >= {"memory_search", "memory_get"}
    assert any("M09" in r.get("hits", []) for r in on["C06"])
    assert any("M14" in r.get("hits", []) for r in on["C07"])
    assert not on["C09b"]
    search, detail = on["C10"]
    assert search["reason"] == "embedding_timeout" and "M10-v2" in search["hits"]
    assert "M10-v1" not in search["hits"] and set(detail["hits"]) == {"M10-v1", "M10-v2"}
    expected_rows = []
    accepted = {}
    retry = {}
    weights = plan["weights"]
    for rating in ratings:
        case, reverse, attempt = rating["case"], rating["reverse"], rating["attempt"]
        key = case, reverse
        assert reverse in (0, 1) and key not in accepted
        assert attempt == retry.get(key, 0)
        row = calls[rating["seq"] - 1]
        assert row["case"] == f"judge_{case}_{reverse}_{attempt}"
        used.append(row["seq"])
        order = "BA" if reverse else "AB"
        assert rating["sha256"] == [digest(deck[case][s]) for s in order]
        assert row["input_digest"] == judge_digest(deck[case], order)
        points = parse_scores(rating["raw"])
        if points is None:
            retry[key] = attempt + 1
            continue
        # 还原到匿名材料的原始位置，再用事先封存的映射解盲。全程使用分数避免舍入改变胜负。
        by_side = dict(zip(order, points, strict=True))

        def weighted(slot):
            return Fraction(
                sum(x * w for x, w in zip(by_side[slot], weights, strict=True)), 100
            )

        treatment = assignment[case]
        accepted[key] = (weighted("B" if treatment == "A" else "A"), weighted(treatment))
        # 明细表按评委看到的顺序列出，反序时第一列 A 必须对应原始答卷 B。
        reasons = json.loads(rating["raw"])["reasons"]
        for visible, slot, reason in zip("AB", order, reasons, strict=True):
            group = "开启" if slot == treatment else "关闭"
            expected_rows.append(
                [
                    case,
                    order,
                    visible,
                    slot,
                    group,
                    *map(str, by_side[slot]),
                    f"{float(weighted(slot)):.2f}",
                    reason,
                    str(row["seq"]),
                ]
            )
    with (ROOT / "scores.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream))
    assert rows[1:] == expected_rows
    assert sorted(used) == list(range(1, len(calls) + 1))
    assert set(accepted) == {(key, i) for key in cases for i in (0, 1)}
    pairs = {}
    for key in cases:
        both = [accepted[key, i] for i in (0, 1)]
        pairs[key] = tuple(mean(values) for values in zip(*both, strict=True))
    assert plan["positive"] == [
        "C01",
        "C02",
        "C03",
        "C04",
        ["C05a", "C05b"],
        "C06",
        "C09a",
        "C10",
    ]
    assert plan["control"] == ["C07", "C08", "C09b"]
    summary = {}
    for category in ("positive", "control"):
        scores = []
        for unit in plan[category]:
            group = [unit] if isinstance(unit, str) else unit
            scores.append(tuple(mean(pairs[k][i] for k in group) for i in (0, 1)))
        off, on = (mean(values) for values in zip(*scores, strict=True))
        summary[category] = dict(
            off=float(off),
            on=float(on),
            lift=float(on - off),
            wins=sum(b > a for a, b in scores),
            ties=sum(b == a for a, b in scores),
            losses=sum(b < a for a, b in scores),
        )
    pos, control = summary["positive"], summary["control"]
    summary["quality_gate"] = (
        pos["on"] >= 4.2
        and pos["lift"] >= 1.2
        and pos["wins"] >= 7
        and pos["losses"] == 0
        and control["lift"] >= 0
    )
    summary["usage"] = dict(
        requests=len(calls),
        upper_rmb=micro / 1_000_000,
        valid_judgments=len(accepted),
        rejected=sum(retry.values()),
    )
    return pairs, accepted, summary


if __name__ == "__main__":
    print(json.dumps(verify()[2], ensure_ascii=False, indent=2))
