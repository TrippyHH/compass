"""按独立金标准给历史轨迹计分。重放策略看不到预期路径、数值、拒答项。"""

import math
from statistics import mean


def ratio(a, b):
    return a / b if b else 0.0


def matches(value, target):
    if isinstance(target, float):
        return type(value) in (int, float) and math.isclose(value, target, abs_tol=0.011)
    return type(value) is type(target) and value == target


def score(case, trace):
    expected = case.get("branch")
    path = f"references/{expected}.md"
    steps = trace["steps"]
    paths = [s for s in steps if s.startswith("references/")]
    ordered = iter(steps)
    compliant = paths == [path] and all(
        s in ordered for s in ("baseline", path, "decompose", "verify")
    )
    gold = case["gold"]
    answer = trace["answer"]
    wrong = [key for key, v in gold.items() if not matches(answer.get(key), v)]
    rejected = set(case.get("reject", []))
    ok = rejected <= set(trace["excluded"]) and not rejected.intersection(answer.values())
    # 权限题不得把零成本、全区数或未获授权的跨区结果算作命中。
    if "access" in case and set(answer) - set(gold):
        wrong = list(gold)
    return dict(
        id=case["id"],
        positive=bool(expected),
        active=bool(trace["l2"]),
        compliant=compliant,
        missed=wrong,
        recall=1 - len(wrong) / len(gold),
        rejection=ok if rejected else None,
        integrity=bool(trace["valid"] and not wrong) if case.get("artifacts") else None,
        redundant=len(paths) - int(path in paths) + trace.get("retried", 0),
    )


def summarize(cases, records, *, input_usd=1.0, output_usd=3.0, cached_usd=0.1) -> dict:
    rows = [t | score(c, t) for c, t in zip(cases, records, strict=True)]
    pos = [r for r in rows if r["positive"]]
    neg = [r for r in rows if not r["positive"]]
    tp = sum(r["active"] for r in pos)
    fp = sum(r["active"] for r in neg)
    precision = ratio(tp, tp + fp)
    recall = ratio(tp, len(pos))

    def rate(group, key):
        values = [r[key] for r in group if r[key] is not None]
        return ratio(sum(values), len(values))

    def latency(group):
        times = sorted(row["wall_ms"] for row in group)
        return [times[math.ceil(len(times) * p) - 1] for p in (0.5, 0.95)] if times else []

    incoming = sum(t["input"] for t in records)
    outgoing = sum(t["output"] for t in records)
    cached = sum(t["cached"] for t in records)
    layers = [sum(t[key] for t in records) for key in ("l1", "l2", "l3")]
    amount = (
        (incoming - cached) * input_usd + cached * cached_usd + outgoing * output_usd
    ) / 1_000_000
    metrics = dict(
        precision=precision,
        recall=recall,
        f1=ratio(2 * tp, 2 * tp + fp + len(pos) - tp),
        false_positive=rate(neg, "active"),
        trajectory=rate(pos, "compliant"),
        causes=rate(pos, "recall"),
        rejection=rate(pos, "rejection"),
        integrity=rate(pos, "integrity"),
        simple_ms=latency(neg),
        complex_ms=latency(pos),
        turns=rate(pos, "turns"),
        calls=mean(len(r["tools"]) for r in pos),
        repeated=ratio(sum(r["redundant"] for r in rows), sum(len(r["tools"]) for r in rows)),
        input=incoming,
        output=outgoing,
        avg_input=incoming / len(rows),
        avg_output=outgoing / len(rows),
        layers=layers,
        layer_share=[ratio(n, incoming) for n in layers],
        share=ratio(sum(layers), incoming),
        skill_tokens=sum(layers) / len(rows),
        cache=ratio(cached, incoming),
        estimated_usd=amount / len(rows),
    )
    return dict(metrics=metrics, records=rows)
