"""Recompute the retrieval panel. Use PYTHONPATH=apps/agent from the workspace root."""

from collections import Counter
from statistics import median

from tests.memory_eval.rank_replay import experiment, metrics


def summarize_probes(probes):
    panels = []
    for size, label in ((10, "extra"), (100, "main"), (1000, "main")):
        group = [q for q in probes if q["size"] == size and q["batch"] == label]
        for version in ["O", "N"]:
            for mode in ["lexical", "online", "cached"]:
                subset = [q for q in group if q["version"] == version and q["mode"] == mode]
                if not subset:
                    continue
                assert len(subset) == len({q["query"] for q in subset})
                good = [q for q in subset if not q.get("error")]
                row = {
                    "version": version,
                    "mode": mode,
                    "size": size,
                    "n": len(subset),
                    "valid": len(good),
                    "used": sum(q["used"] for q in good),
                    "duration": median(q["ms"] for q in good) if good else None,
                    "vectorCandidates": sum(
                        any("vector" in c["channels"] for c in q["candidates"]) for q in good
                    ),
                    "vectorTop5": sum(
                        any("vector" in c["channels"] for c in q["candidates"][:5]) for q in good
                    ),
                    "miss": [],
                    "at": {},
                }
                for k in (1, 3, 5):
                    totals = Counter()
                    for q in subset:
                        totals.update(metrics(q["required"], q["ranked"], k))
                    row["at"][str(k)] = {
                        col: round(totals[col] / len(subset), 6) if good else None
                        for col in ("precision", "recall", "rr", "ndcg")
                    } | {"found": int(totals["all"])}
                for q in good:
                    absent = set(q["required"]) - set(q["ranked"])
                    ids = {c["id"] for c in q["candidates"]}
                    if absent:
                        row["miss"].append(
                            {
                                "query": q["query"],
                                "outside": sorted(absent - ids),
                                "below": sorted(absent & ids),
                            }
                        )
                panels.append(row)
    return panels


def replay_rank(probes):
    return experiment(
        [q for q in probes if q["version"] == "N" and q["size"] == 100 and q["mode"] == "cached"]
    )
