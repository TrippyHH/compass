"""账本通过运行租约和目标行锁保护，私有内容绑定目标及条目键加密。"""

from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID, uuid5

from sqlalchemy import select

from compass_agent.context_runtime import source_access
from compass_agent.runtime.entities import AgentGoal, AgentGoalEntry
from compass_agent.runtime.private_state import digest
from compass_agent.runtime.store import now
from compass_agent.tools.contracts import ToolRejected, json_bytes


@dataclass
class Entry:
    row: AgentGoalEntry
    body: dict

    @property
    def key(self):
        return self.row.entry_key


def read(store, tx, goal):
    rows = tx.scalars(
        select(AgentGoalEntry)
        .where(AgentGoalEntry.goal_id == goal.id)
        .order_by(AgentGoalEntry.updated_at, AgentGoalEntry.entry_key)
    )
    return {
        r.entry_key: Entry(r, store.private.open(goal.id, r.entry_key, r.private_body))
        for r in rows
    }


def write(store, tx, goal, entries, key, kind, status, body):
    refs = body.get("sourceRefs", [])
    if (
        len(refs) > 256
        or len(json_bytes(refs)) > 512 * 1024
        or len((body.get("text") or "").encode()) > 2048
    ):
        raise ToolRejected("ledger_full")
    old = entries.get(key)
    if old:
        row = old.row
        if row.kind != kind:
            raise ToolRejected("ledger_key_conflict")
        if old.body == body and row.status == status:
            return
    else:
        if len(entries) >= 400:
            raise ToolRejected("ledger_full")
        row = AgentGoalEntry(goal_id=goal.id, entry_key=key, kind=kind)
        tx.add(row)
    row.status = status
    row.private_body = store.private.seal(goal.id, key, body)
    entries[key] = Entry(row, body)
    changed(goal, row)


def changed(goal, row):
    goal.ledger_revision += 1
    goal.updated_at = row.updated_at = now()


def mark(goal, entry, status):
    if entry.row.status != status:
        entry.row.status = status
        changed(goal, entry.row)


def references(bodies):
    # 一次操作内合并重复依赖，不把鉴权结果缓存到下一次请求。
    return list({digest(r): r for b in bodies for r in b.get("sourceRefs", [])}.values())


def visible(store, context, entries, epoch=None):
    entries = {k: v for k, v in entries.items() if v.row.status != "dropped"}
    refs = references(e.body for e in entries.values())
    if refs and not source_access.allows(store, context, refs, epoch=epoch, raise_unavailable=True):
        entries = {
            k: v
            for k, v in entries.items()
            if source_access.allows(
                store, context, v.body.get("sourceRefs", []), epoch=epoch, raise_unavailable=True
            )
        }
    # 传递过滤：即使结论没有直接引用数据源，也不能泄露被隐藏的上游条目。
    while True:
        invalid = [
            k for k, e in entries.items() if not set(e.body.get("dependsOn", [])).issubset(entries)
        ]
        if not invalid:
            return entries
        for k in invalid:
            del entries[k]


def resolve(tx, run):
    pin = run.config_snapshot.get("goal")
    if not pin:
        return None
    return tx.scalar(
        select(AgentGoal)
        .where(AgentGoal.id == UUID(pin["goalId"]), AgentGoal.session_id == run.session_id)
        .with_for_update()
    )


def evidence(store, tx, run, ids, context):
    records = []
    for identifier in ids:
        item = source_access.read_private(store, tx, run.id, "goal-evidence:" + identifier)
        if not item or not source_access.allows(
            store, context, item["sourceRefs"], epoch=run.execution_epoch
        ):
            raise ToolRejected("goal_evidence_forbidden")
        records.append(item)
    return records


def conclusion(store, tx, goal, entries, key, body, resolves=()):
    # 数值相同但表示不同（1 和 1.0）不产生冲突。新证据显式裁决后才释放旧冲突。
    fact = body.get("factKey")

    def pair(b):
        value = b.get("value")
        return (Decimal(str(value)) if value is not None else None, b.get("unit"))

    conflicts = []
    old = entries.get(key)
    if (
        old
        and {k: v for k, v in old.body.items() if k != "conflictsWith"} != body
        and old.row.status in ("done", "conflict")
    ):
        raise ToolRejected("ledger_key_conflict")
    for target in resolves:
        other = entries.get(target)
        if (
            not fact
            or not other
            or other.row.status != "conflict"
            or other.body.get("factKey") != fact
        ):
            raise ToolRejected("invalid_resolution")
        mark(goal, other, "dropped")
    for e in list(entries.values()):
        if (
            not fact
            or e.key == key
            or e.row.kind != "conclusion"
            or e.row.status not in {"done", "conflict"}
            or e.body.get("factKey") != fact
        ):
            continue
        if pair(e.body) != pair(body):
            conflicts.append(e.key)
            mark(goal, e, "conflict")
    if conflicts:
        body = {**body, "conflictsWith": conflicts}
    write(store, tx, goal, entries, key, "conclusion", "conflict" if conflicts else "done", body)


def record(store, tx, goal, entries, run, context, item):
    key = item.key
    if key.startswith(("effect:", "delivery:", "query:", "child:")) or (
        key.startswith(("refresh:", "remedy:")) and item.type != "todo_done"
    ):
        raise ToolRejected("ledger_key_conflict")
    if item.type == "todo_done":
        todo = entries.get(key)
        if not todo or todo.row.kind != "todo" or todo.row.status not in {"open", "done"}:
            raise ToolRejected("unknown_todo")
        mark(goal, todo, "done")
        return
    body = item.model_dump(mode="json", by_alias=True, exclude_none=True)
    records = evidence(store, tx, run, item.evidence_ids, context)
    msg = source_access.assistant_message(tx, run.id)
    body.update(
        sourceRefs=references(records) or (msg.source_refs or [] if msg else []),
        dependsOn=[r["key"] for r in records if r.get("key") in entries],
    )
    if item.type == "conclusion":
        if not set(item.acceptance_ids).issubset(a["id"] for a in goal.contract["acceptance"]):
            raise ToolRejected("unknown_acceptance")
        conclusion(store, tx, goal, entries, key, body, item.resolves)
    else:
        if (
            item.type == "todo"
            and key not in entries
            and sum(e.row.status == "open" for e in entries.values()) >= 30
        ):
            raise ToolRejected("ledger_full")
        write(
            store,
            tx,
            goal,
            entries,
            key,
            item.type,
            "open" if item.type == "todo" else "done",
            body,
        )


def remember(journal, context, key, body, *, reuse=False):
    from compass_agent.context_runtime.source_access import (
        read_private,
        record_sources_locked,
        save_private,
    )
    from compass_agent.execution_context import execution_path

    store = journal.store
    with store.transaction() as tx:
        _, run = store.lock(tx, journal.run_id, context.trusted)
        store.require_epoch(run, journal.epoch)
        goal = resolve(tx, run)
        path = execution_path.get()
        if not goal and "/subagent:" not in path:
            return None
        if goal and goal.status != "active":
            return None
        if reuse:
            if not goal:
                return None
            row = tx.get(AgentGoalEntry, (goal.id, key))
            if not row or row.status != "done":
                return None
            body = store.private.open(goal.id, key, row.private_body)
            # 先核对本次委派范围，再按绑定版本复查来源。临时来源不能跨轮授权。
            refs = body["sourceRefs"]
            allowed = context.allowed_connections
            outside = allowed is not None and any(r.get("connection") not in allowed for r in refs)
            if (
                outside
                or not refs
                or any(r["kind"] == "transient" for r in refs)
                or not source_access.allows(store, context.trusted, refs, raise_unavailable=True)
            ):
                # 只读查询可以按当前权限补查。已完成的写入即使不可见，也不能重新派发。
                if row.kind == "effect":
                    raise ToolRejected("goal_effect_unavailable")
                return None
        refs = body["sourceRefs"]
        if record_sources_locked(store, tx, run, refs, journal.epoch):
            journal.invalidate_replay_checks()
        identifier = str(uuid5(run.id, f"{path}:{context.step_id}:{context.call_id}:{key}"))
        purpose = "goal-evidence:" + identifier
        if not read_private(store, tx, run.id, purpose):
            save_private(store, tx, run, purpose, {**body, "key": key, "path": path}, refs)
            if goal and reuse:
                goal.runtime_state = {
                    **goal.runtime_state,
                    "reusedCalls": goal.runtime_state.get("reusedCalls", 0) + 1,
                }
        if goal and not reuse:
            entries = read(store, tx, goal)
            write(store, tx, goal, entries, key, key.split(":")[0], "done", body)
            if todo := entries.get("refresh:" + key.split(":")[1]):
                mark(goal, todo, "done")
        return identifier, body
