"""把用户确认、版本检查和目标进度变更放进同一个短事务。"""

from uuid import UUID, uuid5

from sqlalchemy import select

from compass_agent.context_runtime.source_access import read_private, save_private
from compass_agent.goal import controller, gate, ledger
from compass_agent.goal.contracts import Complete, Propose, Record
from compass_agent.models.errors import ModelError
from compass_agent.runtime.entities import AgentAction, AgentGoal, AgentSession
from compass_agent.runtime.store import TERMINAL, now, owner_filter
from compass_agent.tools.contracts import ToolRejected


def apply(journal, context, request, grant):
    store = journal.store
    with store.transaction() as tx:
        session, run = store.lock(tx, journal.run_id, context.trusted)
        store.require_epoch(run, journal.epoch)
        if run.status != "running" or run.control_intent:
            raise ToolRejected("run_stopped")
        # 执行中断后以原调用标识重放，不能再次增加版本或重复完成待办。
        token = f"goal-operation:{context.step_id}:{context.call_id}"
        if saved := read_private(store, tx, run.id, token):
            return saved
        goal = controller.current(tx, session.id)
        result = {}
        if isinstance(request, Propose):
            if not grant or grant.get("kind") != "goal_owner":
                raise ToolRejected("goal_confirmation_required")
            action = tx.get(AgentAction, UUID(grant["actionId"]))
            if not action or action.run_id != run.id or action.state != "pending":
                raise ToolRejected("goal_confirmation_required")
            if goal:
                if not request.goal_id:
                    raise ToolRejected("goal_exists")
                if request.goal_id != str(goal.id) or request.expected_revision != goal.revision:
                    raise ToolRejected("goal_stale_revision")
                # 调整范围后，原证据仍可追溯，但旧验收项不能自动证明新目标。
                if goal.contract != request.contract.model_dump(mode="json"):
                    entries = ledger.read(store, tx, goal)
                    for entry in list(entries.values()):
                        if entry.body.get("acceptanceIds"):
                            ledger.write(
                                store,
                                tx,
                                goal,
                                entries,
                                entry.key,
                                entry.row.kind,
                                entry.row.status,
                                {**entry.body, "acceptanceIds": []},
                            )
                goal.revision += 1
                goal.runtime_state = {
                    **goal.runtime_state,
                    "noProgressRounds": 0,
                    "failureRounds": 0,
                }
            elif request.goal_id:
                raise ToolRejected("goal_stale_revision")
            else:
                goal = AgentGoal(
                    id=uuid5(run.id, token),
                    session_id=session.id,
                    created_at=now(),
                    last_settled_ordinal=run.ordinal - 1,
                )
                tx.add(goal)
            goal.contract = request.contract.model_dump(mode="json")
            goal.budget = request.budget.model_dump(mode="json", by_alias=True)
            # 批准改动只确认新版契约。主动暂停需本人恢复，插话暂停由用户轮结算后再恢复。
            if goal.status != "paused":
                controller.transition(goal, "active")
            else:
                goal.updated_at = now()
            tx.flush()
            if goal.status == "active" and controller.limit_reached(goal):
                controller.transition(goal, "budget_limited", "budget_exhausted")
            run.config_snapshot = {**run.config_snapshot, "goal": controller.binding(goal)}
            action.state, action.updated_at = "applied", now()
            action.receipt = {"goalId": str(goal.id), "revision": goal.revision}
        else:
            if (
                not goal
                or goal.status != "active"
                or run.config_snapshot.get("goal", {}).get("goalId") != str(goal.id)
            ):
                raise ToolRejected("goal_not_active")
            entries = ledger.read(store, tx, goal)
            if isinstance(request, Record):
                for item in request.items:
                    ledger.record(store, tx, goal, entries, run, context.trusted, item)
            elif isinstance(request, Complete):
                if not request.use_current and request.expected_revision != goal.revision:
                    raise ToolRejected("goal_stale_revision")
                result = gate.complete(
                    store,
                    tx,
                    goal,
                    entries,
                    ledger.visible(store, context.trusted, entries, journal.epoch),
                )
                if result["accepted"]:
                    # 记录真正通过验收的轮次。慢任务即使晚于终轮执行，也不能把中间结果当作结论。
                    goal.runtime_state = {**goal.runtime_state, "completedRunId": str(run.id)}
            else:
                controller.transition(goal, "blocked", "needs_user_decision")
                goal.runtime_state = {**goal.runtime_state, "reason": request.reason}
        result.update(
            goalId=str(goal.id),
            revision=goal.revision,
            status=goal.status,
            ledgerRevision=goal.ledger_revision,
        )
        save_private(store, tx, run, token, result, None)
    journal.goal_bound = True
    journal.memory_goal_id = UUID(result["goalId"])
    return result


def view(store, sid, context):
    with store.transaction() as tx:
        session = tx.scalar(
            select(AgentSession).where(AgentSession.id == sid, *owner_filter(context))
        )
        if not session:
            raise ModelError("not_found", 404)
        goal = tx.scalar(
            select(AgentGoal)
            .where(AgentGoal.session_id == sid)
            .order_by(AgentGoal.created_at.desc())
            .limit(1)
        )
        if not goal:
            return {"goal": None, "runId": None, "automatic": False}
        from compass_agent.runtime.entities import AgentRun

        run = tx.scalar(
            select(AgentRun)
            .where(AgentRun.session_id == sid)
            .order_by(AgentRun.ordinal.desc())
            .limit(1)
        )
        pinned = run.config_snapshot.get("goal", {}) if run else {}
        here = bool(run and pinned.get("goalId") == str(goal.id))
        epoch = run.execution_epoch if here and run.status not in TERMINAL else None
        entries = ledger.visible(store, context, ledger.read(store, tx, goal), epoch)
        tokens, cost = goal.tokens_used, goal.cost_used_microusd
        if here and run.ordinal > goal.last_settled_ordinal:
            t, c = controller.usage(tx, run.id)
            tokens += t
            cost += c
        b = goal.budget
        todos = [e.body["title"] for e in entries.values() if e.row.status == "open"]
        return {
            "runId": str(run.id) if here else None,
            "automatic": bool(here and pinned.get("round") and run.status not in TERMINAL),
            "goal": {
                "goalId": str(goal.id),
                "revision": goal.revision,
                "status": goal.status,
                "reasonCode": goal.reason_code,
                "reason": goal.runtime_state.get("reason")
                if goal.reason_code == "needs_user_decision"
                else None,
                "contract": goal.contract,
                "budget": b,
                "satisfied": gate.satisfied(entries),
                "todos": todos,
                "counts": {
                    "openTodos": len(todos),
                    "reusedCalls": goal.runtime_state.get("reusedCalls", 0),
                    "conflicts": sum(e.row.status == "conflict" for e in entries.values()),
                    "stale": sum(e.row.status == "stale" for e in entries.values()),
                },
                "usage": {
                    "rounds": goal.rounds_started,
                    "tokens": tokens,
                    "costMicrousd": cost,
                    "tokensPct": 100 * tokens // b["tokens"],
                    "costPct": 100 * cost // b["costMicrousd"],
                    "overrun": tokens > b["tokens"] or cost > b["costMicrousd"],
                },
            },
        }
