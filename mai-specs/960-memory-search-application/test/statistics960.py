"""Recompute the paired lesson 34 summaries from the released, blinded grades.

The primary dataset has one question per independent intent. Variants are never
pooled with the primary questions. Durations are seconds unless suffixed Ms.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from statistics import median

ARMS = ("OA", "OB", "OC", "OD", "NA", "NB", "NC", "ND")
COMPARISONS = ("NC-OC", "NC-NB", "OC-OB", "NB-OB", "NA-OA", "ND-OD", "NC-NA", "OC-OA")
SPLITS = ("Q", "H")


def ratio(hit: int, n: int) -> dict:
    return {"hit": hit, "n": n, "rate": hit / n if n else None}


def distribution(values) -> dict:
    measured = sorted(x for x in values if x is not None)
    n = len(measured)
    return {
        "n": n,
        "p50": median(measured) if n else None,
        "p95": measured[math.ceil(0.95 * n) - 1] if n else None,
    }


def searches(row: dict) -> list[dict]:
    return [event for event in row["recall"] if event["tool"] == "memory_search"]


def cost(rows: list[dict]) -> dict:
    """Charge all physical generation calls, even on failed tasks."""
    sent = sum(r["sent"] for r in rows)
    metered = sum(r["metered"] for r in rows)
    known = sum(r["micro_usd"] or 0 for r in rows) / 1_000_000
    complete = all(r["micro_usd"] is not None or not r["sent"] for r in rows)
    usd = known if rows and complete and metered == sent else None
    passed = sum(r["ok"] for r in rows)
    return {
        "sent": sent,
        "metered": metered,
        "knownUsd": known,
        "usd": usd,
        "perPassUsd": usd / passed if usd is not None and passed else None,
    }


def durations(rows: list[dict]) -> dict:
    queue = (
        round(r["elapsed_s"] - r["execution_s"], 6)
        for r in rows
        if r["elapsed_s"] is not None and r["execution_s"] is not None
    )
    return {
        "execution": distribution(r["execution_s"] for r in rows),
        "elapsed": distribution(r["elapsed_s"] for r in rows),
        "queue": distribution(queue),
    }


def performance(rows: list[dict]) -> dict:
    return {
        "n": len(rows),
        "passed": sum(r["ok"] for r in rows),
        "cost": cost(rows),
        **durations(rows),
    }


def trigger(cases: dict, rows: dict, called: set) -> dict:
    work = {key for key, r in rows.items() if r["work"]}
    available = {key for key in work if rows[key]["available"]}
    searchable = {key for key in work if rows[key].get("searchAvailable", rows[key]["available"])}
    yes = {key for key in rows if cases[key]["trigger"] is True}
    no = {key for key in rows if cases[key]["trigger"] is False}
    optional = rows.keys() - yes - no
    tp, fp, fn = len(yes & called), len(no & called), len(yes - called)
    denom = 2 * tp + fp + fn
    return {
        "availability": ratio(len(available), len(work)),
        "recall": ratio(tp, len(yes)),
        "searchAvailability": ratio(len(searchable), len(work)),
        "conditional": ratio(len(searchable & yes & called), len(searchable & yes)),
        "falseRate": ratio(fp, len(no)),
        "optional": ratio(len(optional & called), len(optional)),
        "precision": ratio(tp, tp + fp),
        "f1": 2 * tp / denom if denom else None,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": len(no - called),
        "noWork": sorted(rows.keys() - work),
        "unavailable": sorted(work - available),
        "missed": sorted(yes - called),
        "unnecessary": sorted(no & called),
    }


def vector(rows: dict) -> dict:
    calls = [(key, e.get("trace") or {}) for key, r in rows.items() for e in searches(r)]
    traces = [trace for _, trace in calls]
    known = [trace for trace in traces if isinstance(trace.get("vector_used"), bool)]
    used = sum(trace["vector_used"] for trace in known)
    return {
        "used": ratio(used, len(calls)),
        "missingTrace": len(calls) - len(known),
        "vectorSelected": sum(
            any("vector" in c["channels"] and c["selected"] for c in e["candidates"])
            for r in rows.values()
            for e in searches(r)
            if "candidates" in e
        ),
        "fallback": len(known) - used,
        "unconfirmed": sorted({k for k, t in calls if t.get("vector_used") is not True}),
        "embeddingMs": distribution(t.get("embedding_ms") for t in traces),
        "toolMs": distribution(t.get("tool_ms") for t in traces),
        "searchMs": distribution(t.get("search_ms") for t in traces),
        "outcomes": dict(Counter(t.get("embedding_outcome") or "unknown" for t in traces)),
        "vectorCandidates": sum((t.get("channel_hits") or {}).get("vector", 0) for t in known),
    }


def application(cases: dict, rows: dict, replaced: set) -> dict:
    """Keep correct content distinct from verifiable delivery and retrieval."""
    needed, covered, search_needed, search_found = set(), set(), set(), set()
    for key, row in rows.items():
        case = cases[key]
        expected = set(case["oracle"])
        if not expected:
            continue
        needed.add(key)
        observed = {item for event in row["recall"] for item in event["items"]}
        if expected <= observed.union(row["preload"]):
            covered.add(key)
        current = set(case.get("searchRequired", expected - replaced))
        if case["trigger"] is True and current:
            search_needed.add(key)
            if current <= {item for event in searches(row) for item in event["items"]}:
                search_found.add(key)

    return {
        "preloaded": ratio(sum(bool(r["preload"]) for r in rows.values()), len(rows)),
        "preloadedCount": sum(len(r["preload"]) for r in rows.values()),
        "covered": ratio(len(covered), len(needed)),
        "searchCovered": ratio(len(search_found), len(search_needed)),
        "afterCoverage": ratio(sum(rows[k]["ok"] for k in covered), len(covered)),
        "afterCoverageAnswer": ratio(sum(rows[k]["answerOk"] for k in covered), len(covered)),
        "incomplete": sorted(needed - covered),
        "searchIncomplete": sorted(search_needed - search_found),
        "unusedOrIncorrect": sorted(k for k in covered if not rows[k]["answerOk"]),
    }


def group(cases: dict, rows: dict, replaced: set) -> dict:
    called = {key for key, row in rows.items() if searches(row)}
    ledger = [r for key, r in rows.items() if cases[key]["ledger"]]
    totals = performance(list(rows.values()))
    return {
        **totals,
        "score": 100 * totals["passed"] / len(rows) if rows else None,
        "answerPassed": sum(r["answerOk"] for r in rows.values()),
        "failed": sorted(k for k, r in rows.items() if not r["ok"]),
        "status": dict(Counter(r["status"] for r in rows.values())),
        "reasons": dict(Counter(r["reason"] for r in rows.values() if r.get("reason"))),
        "ledger": ratio(sum(bool(r["ledger_reads"]) for r in ledger), len(ledger)),
        "trigger": trigger(cases, rows, called),
        "vector": vector(rows),
        "application": application(cases, rows, replaced),
        "bySearch": {
            "yes": performance([rows[k] for k in sorted(called)]),
            "no": performance([r for k, r in rows.items() if k not in called]),
        },
    }


@lru_cache(maxsize=512)
def bootstrap_ci(n: int, wins: int, losses: int) -> tuple[float, float]:
    """Exact percentile bootstrap of paired differences, one draw per intent.

    Each independent intent contributes -1, 0 or 1. Convolution counts all n**n
    resamplings with replacement. No random seed or Monte Carlo error is involved.
    """
    mass = {0: 1}
    for _ in range(n):
        counts = defaultdict(int)
        for change, count in mass.items():
            counts[change + 1] += count * wins
            counts[change - 1] += count * losses
            counts[change] += count * (n - wins - losses)
        mass = counts

    def percentile(fortieths: int) -> float:
        cumulative = 0
        for change, count in sorted(mass.items()):
            cumulative += count
            if 40 * cumulative >= fortieths * n**n:
                return 100 * change / n
        raise AssertionError("Incomplete bootstrap distribution")

    return percentile(1), percentile(39)


def mcnemar(wins: int, losses: int) -> float:
    discordant = wins + losses
    tail = sum(math.comb(discordant, i) for i in range(min(wins, losses) + 1))
    return min(1.0, 2 * tail / 2**discordant)


def pair(keys: list[str], new: dict, old: dict) -> dict:
    winners = [k for k in keys if new[k]["ok"] and not old[k]["ok"]]
    losers = [k for k in keys if old[k]["ok"] and not new[k]["ok"]]
    wins, losses, n = len(winners), len(losers), len(keys)
    both = sum(old[k]["ok"] and new[k]["ok"] for k in keys)
    differences = [
        round(new[k]["execution_s"] - old[k]["execution_s"], 6)
        for k in keys
        if old[k]["execution_s"] is not None and new[k]["execution_s"] is not None
    ]
    old_cost = cost([old[k] for k in keys])["usd"]
    new_cost = cost([new[k] for k in keys])["usd"]
    change = None if old_cost is None or new_cost is None else round(new_cost - old_cost, 6)
    return {
        "n": n,
        "wins": wins,
        "losses": losses,
        "both": both,
        "neither": n - wins - losses - both,
        "net": wins - losses,
        "delta": 100 * (wins - losses) / n if n else None,
        "ci95": list(bootstrap_ci(n, wins, losses)) if n else None,
        "p": mcnemar(wins, losses) if n else None,
        "winIds": sorted(winners),
        "lossIds": sorted(losers),
        "medianDelta": median(differences) if differences else None,
        "faster": sum(d < 0 for d in differences),
        "slower": sum(d > 0 for d in differences),
        "tied": differences.count(0),
        "timed": len(differences),
        "costDeltaUsd": change,
        "costDeltaPct": 100 * change / old_cost if change is not None and old_cost else None,
    }


def compare(cases: dict, new: dict, old: dict) -> dict:
    def partition(dimension) -> dict:
        buckets = defaultdict(list)
        for key, case in cases.items():
            buckets[dimension(case)].append(key)
        return {label: pair(keys, new, old) for label, keys in buckets.items()}

    return {
        **pair(list(cases), new, old),
        "slices": {
            split: pair([k for k in cases if k.startswith(split)], new, old) for split in SPLITS
        },
        "by": {
            "group": partition(lambda c: c["group"]),
            "trigger": partition(
                lambda c: {True: "yes", False: "no", None: "optional"}[c["trigger"]]
            ),
            "ledger": partition(lambda c: "yes" if c["ledger"] else "no"),
            "memory": partition(lambda c: str(len(c["oracle"]))),
        },
    }


def summarize(data: dict) -> dict:
    cases, controls, rows = data["cases"], data["controls"], data["rows"]
    if cases.keys() & controls.keys() or not cases:
        raise ValueError("Expected disjoint controls and nonempty primary cases")
    expected = {arm + k for arm in ARMS for k in cases}
    expected.update(arm + k for arm in ("OD", "ND") for k in controls)
    if expected != rows.keys():
        raise ValueError(
            f"Missing {sorted(expected - rows.keys())}, extra {sorted(rows.keys() - expected)}"
        )
    for key, row in rows.items():
        if any(type(row[field]) is not bool for field in ("ok", "answerOk", "available", "work")):
            raise ValueError(f"{key} has non-boolean grades or tool status")
        if not 0 <= row["metered"] <= row["sent"]:
            raise ValueError(f"{key} has inconsistent billing counts")

    replaced = {s["replaces"] for s in data.get("seeds", {}).values() if s.get("replaces")}
    primary = {arm: {k: rows[arm + k] for k in cases} for arm in ARMS}
    return {
        "groups": {arm: group(cases, values, replaced) for arm, values in primary.items()},
        "controls": {
            arm: group(controls, {k: rows[arm + k] for k in controls}, replaced)
            for arm in ("OD", "ND")
        },
        "pairs": {
            label: compare(cases, primary[label[:2]], primary[label[3:]]) for label in COMPARISONS
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        parser.error("Choose a separate output path")
    data = json.loads(args.input.read_text(encoding="utf-8"))
    content = json.dumps(summarize(data), ensure_ascii=False, allow_nan=False, indent=2)
    args.output.write_text(content + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
