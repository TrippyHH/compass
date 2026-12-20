"""复核来源并向下游传播失效，不使用历史摘要恢复权限。"""

from compass_agent.context_runtime.pipeline import sources
from compass_agent.goal import ledger


def refresh(store, tx, goal, entries, context, epoch):
    versions = sources(tx, context.scope)
    stale = set()
    for key, e in entries.items():
        if e.row.kind != "query" or e.row.status != "done":
            continue
        if any(
            k in versions and versions[k] != v for k, v in e.body.get("dataVersion", {}).items()
        ):
            stale.add(key)
    for key in stale:
        ledger.mark(goal, entries[key], "stale")
        ledger.write(
            store,
            tx,
            goal,
            entries,
            "refresh:" + key.split(":")[1],
            "todo",
            "open",
            {"title": "连接版本变化，重新执行原查询", "required": True},
        )
    visible = ledger.visible(store, context, entries, epoch)
    for key, e in entries.items():
        if e.row.status == "stale" or e.row.kind == "effect":
            continue
        if key not in visible or stale.intersection(e.body.get("dependsOn", [])):
            ledger.mark(goal, e, "dropped")
    goal.runtime_state = {**goal.runtime_state, "checkedRevision": goal.revision}
    return ledger.visible(store, context, entries, epoch)
