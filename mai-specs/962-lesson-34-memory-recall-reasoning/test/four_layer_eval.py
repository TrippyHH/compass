"""Recompute the lesson 34 metrics from the released answer reviews and ranked result IDs."""

import json
from collections import Counter
from math import ceil, log2
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).parent
ARMS = ("A", "B", "C", "D")


def fraction(numerator, denominator):
    return round(numerator / denominator, 5) if denominator else None


def ranking_metrics(query, limit):
    if limit < 1:
        raise ValueError("Expected positive rank limit")
    required = set(query["required"])
    if not required:
        raise ValueError("A retrieval probe requires at least one gold ID")
    results = query["ranked"][:limit]
    if len(set(results)) != len(results):
        raise ValueError("Duplicate result ID")
    positions = [rank for rank, key in enumerate(results, 1) if key in required]
    gain = sum(1 / log2(rank + 1) for rank in positions)
    ideal = sum(1 / log2(rank + 1) for rank in range(1, min(len(required), limit) + 1))
    return {
        "all": int(required.issubset(results)),
        "recall": len(positions) / len(required),
        "precision": len(positions) / limit,
        "ndcg": gain / ideal,
        "reciprocal_rank": 1 / positions[0] if positions else 0,
    }


def retrieval_metrics(bank, experiments):
    core = {key for key, row in bank["seeds"].items() if not row.get("control_scope")} - {
        row["replaces"] for row in bank["seeds"].values() if "replaces" in row
    }
    if any(not set(p["required"]).issubset(core) for p in bank["probes"]):
        raise ValueError("Probe requires a hidden record")
    expected = {(p["query"], tuple(p["required"])) for p in bank["probes"]}
    if set(experiments) != {"10", "100", "1000"} or len(expected) != len(bank["probes"]):
        raise ValueError("Invalid retrieval design")
    summary = {}
    for size in ("10", "100", "1000"):
        if len(experiments[size]) != len(expected) * 2:
            raise ValueError("Unexpected number of searches")
        summary[size] = {}
        for mode in ("lexical", "hybrid"):
            probes = [p for p in experiments[size] if p["mode"] == mode]
            observed = {(p["query"], tuple(p["required"])) for p in probes}
            if observed != expected or len(probes) != len(expected):
                raise ValueError("Missing, extra or repeated probe")
            allowed = core | {f"noise{i:03}" for i in range(1, int(size) - len(core) + 1)}
            if any(len(p["ranked"]) > 5 or not set(p["ranked"]) <= allowed for p in probes):
                raise ValueError("Scope or version isolation failure")
            times = sorted(p["ms"] for p in probes)
            result = {"n": len(probes), "p95_ms": times[ceil(len(times) * 0.95) - 1]}
            for limit in (1, 3, 5):
                rows = [ranking_metrics(p, limit) for p in probes]
                result[str(limit)] = {k: round(mean(r[k] for r in rows), 5) for k in rows[0]}
                result[str(limit)]["all_count"] = sum(r["all"] for r in rows)
            summary[size][mode] = result
    return summary


def trigger_metrics(bank, runs):
    counts = Counter(tp=0, fp=0, fn=0, tn=0)
    exposed = []
    blocked = []
    for key, case in bank["cases"].items():
        if case["trigger"] is None:
            continue
        invoked = any(call["tool"] == "memory_search" for call in runs["C" + key]["recall"])
        if case["trigger"]:
            if "memory_search" in runs["C" + key]["memory_tools"]:
                exposed.append(key)
            else:
                blocked.append(key)
        counts[("tp" if invoked else "fn") if case["trigger"] else ("fp" if invoked else "tn")] += 1
    tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
    return {
        **counts,
        "available": exposed,
        "unavailable": blocked,
        "precision": fraction(tp, tp + fp),
        "recall": fraction(tp, tp + fn),
        "f1": fraction(2 * tp, 2 * tp + fp + fn),
        "unnecessary": fraction(fp, fp + counts["tn"]),
    }


def passed(case, row):
    return (
        row["status"] == "completed"
        and bool(row["answer"].strip())
        and (not case["ledger"] or row["ledger_reads"] > 0)
        and row["review"]["correct"]
    )


def arm_metrics(cases, runs, arm):
    trials = [(case, runs[arm + key]) for key, case in cases.items()]
    rows = [row for _, row in trials]
    success = sum(passed(case, row) for case, row in trials)
    cost = sum(row["micro_usd"] for row in rows)
    return {
        "n": len(rows),
        "success": success,
        "delivered": sum(bool(r["answer"]) for r in rows),
        "clarification": sum(r["review"]["clarification"] for r in rows),
        "requests": sum(r["sent"] for r in rows),
        "metered": sum(r["metered"] for r in rows),
        "usd": cost / 1_000_000,
        "usd_per_pass": round(cost / 1_000_000 / success, 4) if success else None,
        "tokens": {
            name: sum(r["tokens"].get(name, 0) for r in rows)
            for name in ("input_tokens", "cached_tokens", "output_tokens")
        },
        "median_execution_s": round(median(r["execution_s"] for r in rows), 3),
        "median_elapsed_s": round(median(r["elapsed_s"] for r in rows), 3),
    }


def pairs(cases, runs, left, right):
    groups = {"gains": [], "losses": [], "both": [], "neither": []}
    for key, case in cases.items():
        before, after = (passed(case, runs[arm + key]) for arm in (left, right))
        result = ("both" if before else "gains") if after else ("losses" if before else "neither")
        groups[result].append(key)
    return groups


def evaluate(bank, runs, experiments):
    expected = {arm + key for arm in ARMS for key in bank["cases"]}
    expected.update("D" + key for key in bank["controls"])
    if set(runs) != expected:
        raise ValueError("Unexpected comparison arms or missing trials")
    for field in ("id", "session"):
        if len({r[field] for r in runs.values()}) != len(expected):
            raise ValueError(f"Reused {field}")
    hidden = {k for k, seed in bank["seeds"].items() if seed.get("control_scope")}
    for key, run in runs.items():
        if run["model"] != "gpt-6.1-sol" or not run["sent"]:
            raise ValueError(f"Missing or unexpected model for {key}")
        if key[0] != "C" and (run["recall"] or run["memory_tools"]):
            raise ValueError(f"Unexpected tools for {key}")
        if any(hidden.intersection(call["items"]) for call in run["recall"]) or hidden.intersection(
            run["preload"]
        ):
            raise ValueError(f"Unexpected scope for {key}")
        if key[0] in ("B", "C") and (
            runs["B" + key[1:]]["preload"] != runs["C" + key[1:]]["preload"]
            or not set(run["preload"]).issubset(bank["preload"])
        ):
            raise ValueError(f"Inconsistent preload for {key}")
        if key[0] == "A" and run["preload"]:
            raise ValueError(f"Unexpected preload for {key}")
        spec = (bank["cases"] | bank["controls"])[key[1:]]
        if (
            key[0] in ("B", "C")
            and spec["group"] == "预加载"
            and not set(spec["oracle"]).issubset(run["preload"])
        ):
            raise ValueError(f"Missing required preload for {key}")
        if key[0] == "D" and set(run["preload"]) != set(spec["oracle"]):
            raise ValueError(f"Invalid controlled context for {key}")
        if run["execution_s"] < 0 or run["elapsed_s"] < run["execution_s"]:
            raise ValueError(f"Inconsistent timing for {key}")
        for call in run["recall"]:
            if call["tool"] not in run["memory_tools"]:
                raise ValueError(f"Tool not available for {key}")
            if call["tool"] == "memory_search":
                trace = call["trace"]
                if trace["vector_used"] != (call["mode"] == "hybrid"):
                    raise ValueError(f"Inconsistent retrieval mode for {key}")
        if run["metered"] != run["sent"] or run["micro_usd"] < 0:
            raise ValueError(f"Incomplete cost for {key}")
        if run["passed"] != passed(spec, run):
            raise ValueError(f"Inconsistent score for {key}")
        if (
            not all(
                isinstance(run["review"][field], bool) for field in ("correct", "clarification")
            )
            or not run["review"]["note"].strip()
        ):
            raise ValueError(f"Unreviewed answer for {key}")
    groups = {arm: arm_metrics(bank["cases"], runs, arm) for arm in ARMS}
    return {
        "decision": trigger_metrics(bank, runs),
        "retrieval": retrieval_metrics(bank, experiments),
        "controls": arm_metrics(bank["controls"], runs, "D"),
        "groups": groups,
        "comparisons": {
            right + "-" + left: pairs(bank["cases"], runs, left, right)
            for left, right in ("AB", "BC", "AC", "CD")
        },
    }


if __name__ == "__main__":
    gold = json.loads((ROOT / "retail-gold-v3.json").read_text())
    report = json.loads((ROOT / "retail-four-layer.json").read_text())
    summary = evaluate(gold, report["runs"], report["probes"])
    if gold["version"] != report["version"] or summary != report["summary"]:
        raise ValueError("Published metrics differ from observation-level scores")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
