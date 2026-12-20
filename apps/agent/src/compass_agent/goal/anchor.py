"""目标锚点属于本次模型请求的固定前缀，不进入聊天历史或摘要。"""

import json

from compass_agent.context_runtime.source_access import record_sources_locked
from compass_agent.goal import gate, ledger
from compass_agent.goal.resume import refresh
from compass_agent.harness.autonomy import AutonomyStopped


def assemble(journal, context, budget):
    store = journal.store
    with store.transaction() as tx:
        _, run = store.lock(tx, journal.run_id, context)
        store.require_epoch(run, journal.epoch)
        goal = ledger.resolve(tx, run)
        if not goal or goal.status in {"completed", "canceled"}:
            return None
        if goal.status != "active":
            # 插话时目标已经暂停。只提供修改所需的版本和契约，不触发下一阶段或旧查询。
            if run.config_snapshot["goal"]["round"]:
                return None
            meta = {
                "goalId": str(goal.id),
                "expectedRevision": goal.revision,
                "status": goal.status,
                "contract": goal.contract,
                "budget": goal.budget,
            }
            return "当前目标未运行。仅在用户要求修改时重新提议。" + json.dumps(
                meta, ensure_ascii=False
            )
        entries = ledger.read(store, tx, goal)
        if goal.runtime_state.get("checkedRevision") != goal.revision or goal.runtime_state.get(
            "checkedRun"
        ) != str(run.id):
            entries = refresh(store, tx, goal, entries, context, journal.epoch)
            goal.runtime_state = {**goal.runtime_state, "checkedRun": str(run.id)}
        else:
            entries = ledger.visible(store, context, entries, journal.epoch)
        tokens = goal.tokens_used + getattr(budget, "tokens", 0)
        cost = goal.cost_used_microusd + getattr(budget, "cost_microusd", 0)
        left = 1 - tokens / goal.budget["tokens"]
        money = 1 - cost / goal.budget["costMicrousd"]
        if min(left, money) <= 0:
            raise AutonomyStopped("token_budget" if left <= 0 else "cost_budget")
        if record_sources_locked(
            store, tx, run, ledger.references(e.body for e in entries.values()), journal.epoch
        ):
            journal.invalidate_replay_checks()
        pin = run.config_snapshot["goal"]
        return render(goal, entries, pin, left, money)


def render(goal, entries, pin, left, money):
    """只渲染已授权的条目。离线实验也沿用同一个固定前缀。"""
    lines = [
        f'<goal_anchor revision="{goal.revision}" '
        f'round="{goal.rounds_started}/{goal.budget["maxRounds"]}">',
        "目标与约束：" + json.dumps(goal.contract, ensure_ascii=False),
        "目标编号：" + str(goal.id),
        "已支撑验收项：" + ",".join(gate.satisfied(entries)),
        f"剩余 Token {left:.0%}，费用 {money:.0%}",
    ]
    if pin["round"]:
        lines.append("本轮自动继续，从必需待办开始。")
    if min(left, money) < 0.1 or goal.rounds_started >= goal.budget["maxRounds"]:
        lines.append("收尾：停止新分析，汇报已完成项、剩余项和下一步。")
    for label, kinds, statuses, limit in [
        ("未完成待办", {"todo"}, {"open"}, 30),
        ("失败记录", {"failure"}, {"done"}, 10),
        ("待核与补查", {"conclusion", "query"}, {"conflict", "stale"}, 10),
        ("已完成，勿重复", {"query", "effect", "delivery"}, {"done"}, 30),
        ("阶段结论", {"conclusion"}, {"done"}, 20),
    ]:
        items = [e for e in entries.values() if e.row.kind in kinds and e.row.status in statuses]
        if not items:
            continue
        lines.append(f"{label}（共 {len(items)} 条）")
        # 补查、验收打回也会产生待办。超限时保留受保护项的标识、标题与证据，
        # 只对普通历史采用最近 N 条，避免最早的必需任务和失败路径悄悄消失。
        protected = kinds in ({"todo"}, {"failure"})
        shown = items if protected else items[-limit:]
        compact = protected and len(shown) > limit
        for e in sorted(shown, key=lambda e: not e.body.get("required", True)):
            fields = {"title", "required", "evidenceIds"}
            if not compact:
                fields.update({"value", "unit", "conflictsWith"})
            data = {k: v for k, v in e.body.items() if k in fields}
            lines.append(f"[{e.key}] " + json.dumps(data, ensure_ascii=False))
    return "\n".join([*lines, "</goal_anchor>"])
