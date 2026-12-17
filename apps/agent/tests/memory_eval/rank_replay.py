"""Replay authorized candidates without changing Memory eligibility or the retriever."""

import math
from collections.abc import Iterable, Sequence
from typing import Any

from compass_agent.memory.labels import normalized, whole_label

NAMESPACES = frozenset({"topic", "tag", "region", "channel", "entity", "scene"})


def coverage(tags: Iterable[str], query: str) -> float:
    labels = set()
    for tag in tags:
        value = normalized(tag)
        name, sep, suffix = value.partition(":")
        if sep and name.strip() in NAMESPACES:
            value = suffix.strip()
        if value:
            labels.add(value)
    text = normalized(query)
    return sum(whole_label(label, text) for label in labels) / len(labels) if labels else 0.0


def replay(candidates: Sequence[dict[str, Any]], weight: float) -> list[str]:
    """Source order is Memory's deterministic final-score, creation-time and ID order."""
    if not math.isfinite(weight) or weight < 0:
        raise ValueError("Invalid weight")
    if len({c["id"] for c in candidates}) != len(candidates):
        raise ValueError("Expected a deduplicated union")
    if weight == 0:
        return [c["id"] for c in candidates]
    ranked = sorted(candidates, key=lambda c: -c["score"] * (1 + weight * c["coverage"]))
    return [c["id"] for c in ranked]


def metrics(required: Iterable[str], ranked: Sequence[str], k: int) -> dict[str, float]:
    targets = set(required)
    if not targets or k < 1:
        raise ValueError("Use positive probes and positive cutoffs")
    hits = [i for i, item in enumerate(dict.fromkeys(ranked[:k]), 1) if item in targets]
    ideal = sum(1 / math.log2(i + 1) for i in range(1, min(k, len(targets)) + 1))
    return {
        "all": float(len(hits) == len(targets)),
        "precision": len(hits) / k,
        "recall": len(hits) / len(targets),
        "rr": 1 / hits[0] if hits else 0,
        "ndcg": sum(1 / math.log2(i + 1) for i in hits) / ideal,
    }


def experiment(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    train = [r for r in rows if not r.get("heldout")]
    test = [r for r in rows if r.get("heldout")]
    if not train or not test:
        raise ValueError("Both tuning and held-out intents are required")
    if {k for r in train for k in r["required"]} & {k for r in test for k in r["required"]}:
        raise ValueError("Leaking intent across partitions")

    def evaluate(group, weight):
        results = []
        for row in group:
            top = replay(row["candidates"], weight)
            needed = set(row["required"])
            results.append((needed.issubset(top[:5]), bool(needed.intersection(top[:1]))))
        return {
            "weight": weight,
            "found": sum(a for a, _ in results),
            "first": sum(b for _, b in results),
            "n": len(group),
            "results": results,
        }

    grid = [evaluate(train, w) for w in (0, 0.1, 0.25, 0.5, 1)]
    choice = max(grid, key=lambda v: (v["found"], v["first"], -v["weight"]))
    old = evaluate(test, 0)
    new = evaluate(test, choice["weight"])
    safe = all(
        (not a or c) and (not b or d)
        for (a, b), (c, d) in zip(old["results"], new["results"], strict=True)
    )
    return {
        "grid": grid,
        "before": old,
        "after": new,
        "eligible": safe and new["found"] > old["found"],
    }
