"""仅基于可见且仍有效的证据决定完成条件。"""

from compass_agent.goal import ledger
from compass_agent.goal.controller import transition


def satisfied(entries):
    return sorted(
        {
            a
            for e in entries.values()
            if e.row.kind == "conclusion"
            and e.row.status == "done"
            and e.body.get("evidenceIds")
            and all(entries[d].row.status == "done" for d in e.body.get("dependsOn", ()))
            for a in e.body.get("acceptanceIds", [])
        }
    )


def complete(store, tx, goal, entries, visible):
    done = satisfied(visible)
    gaps = {}
    for item in goal.contract["acceptance"]:
        if item["id"] not in done:
            gaps[item["id"]] = "补充验收证据：" + item["text"]
    for e in visible.values():
        if e.row.status in {"conflict", "stale"}:
            gaps[e.key] = "复核：" + e.body["title"]
    for key, title in gaps.items():
        ledger.write(
            store,
            tx,
            goal,
            entries,
            ("remedy:" + key)[:80],
            "todo",
            "open",
            {
                "title": title[:200],
                "required": True,
                # 复核任务可能含结论原文，必须继承它的来源，避免撤权后标题泄露。
                "sourceRefs": visible[key].body.get("sourceRefs", []) if key in visible else [],
            },
        )
    pending = [
        e.key for e in visible.values() if e.row.status == "open" and e.body.get("required", True)
    ]
    if not gaps and not pending:
        transition(goal, "completed")
    return {"accepted": goal.status == "completed", "gaps": [*gaps, *pending]}
