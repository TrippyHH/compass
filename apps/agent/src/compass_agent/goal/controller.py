"""会话锁串行化用户操作、自动续轮和账本结算。"""

import json
import logging
from datetime import timedelta
from uuid import uuid5

from sqlalchemy import String, and_, cast, exists, func, or_, select

from compass_agent.models.errors import ModelError
from compass_agent.runtime.entities import (
    AgentAttempt,
    AgentGoal,
    AgentOutbox,
    AgentRun,
    AgentSession,
    AgentStep,
)
from compass_agent.runtime.store import TERMINAL, now, owner_filter
from compass_agent.schemas import SessionSubmit, TrustedContext

OPEN = ("active", "paused", "blocked", "budget_limited")
logger = logging.getLogger(__name__)


def current(tx, sid):
    return tx.scalar(
        select(AgentGoal)
        .where(AgentGoal.session_id == sid, AgentGoal.status.in_(OPEN))
        .with_for_update()
    )


def binding(goal, number=None):
    return {
        "goalId": str(goal.id),
        "round": number,
        "ledgerRevision": goal.ledger_revision,
        "revision": goal.revision,
    }


def bind_goal(tx, sid, config, number):
    goal = current(tx, sid)
    if number and (not goal or goal.status != "active" or number != goal.rounds_started + 1):
        raise ModelError("goal_stale_revision", 409)
    if goal:
        config["goal"] = binding(goal, number)


def count_start(tx, run):
    # 只在首次被消费者领取时计数。排队取消不消耗轮数，接管也不会重复扣减。
    pinned = run.config_snapshot.get("goal")
    if not pinned or not pinned["round"] or run.started_at:
        return
    goal = current(tx, run.session_id)
    if (
        not goal
        or goal.status != "active"
        or str(goal.id) != pinned["goalId"]
        or goal.revision != pinned["revision"]
        or pinned["round"] != goal.rounds_started + 1
    ):
        raise ModelError("goal_stale_revision", 409)
    goal.rounds_started += 1


def transition(goal, status, reason=None):
    goal.status = status
    goal.reason_code = reason
    goal.updated_at = now()
    goal.retry_after = None
    if status not in OPEN:
        goal.ended_at = goal.updated_at


def cancel_deleted(tx, sid):
    if goal := current(tx, sid):
        transition(goal, "canceled", "session_deleted")


def limit_reached(goal):
    b = goal.budget
    return (
        goal.rounds_started >= b["maxRounds"]
        or goal.tokens_used >= b["tokens"]
        or goal.cost_used_microusd >= b["costMicrousd"]
    )


def usage(tx, rid):
    # 父子模型及辅助模型各自持有已接受的 Attempt。只按步骤指针求和，排除重试副本。
    rows = tx.scalars(
        select(AgentAttempt.budget_receipt)
        .join(AgentStep, AgentStep.accepted_attempt_id == AgentAttempt.id)
        .where(AgentAttempt.run_id == rid)
    ).all()
    return sum(v.get("tokens", 0) for v in rows), sum(v.get("cost_microusd", 0) for v in rows)


def settle(tx, goal, run):
    if run.ordinal <= goal.last_settled_ordinal or run.status not in TERMINAL:
        return
    pinned = run.config_snapshot.get("goal", {})
    if pinned.get("goalId") != str(goal.id):
        return
    tokens, cost = usage(tx, run.id)
    goal.tokens_used += tokens
    goal.cost_used_microusd += cost
    goal.last_settled_ordinal = run.ordinal
    goal.updated_at = now()
    if goal.status == "paused" and goal.reason_code == "user_interrupted" and not pinned["round"]:
        transition(goal, "active")
    if goal.status != "active":
        return
    state = dict(goal.runtime_state)
    if run.status != "canceled":
        state["failureRounds"] = state.get("failureRounds", 0) + 1 if run.status == "failed" else 0
        state["noProgressRounds"] = (
            state.get("noProgressRounds", 0) + 1
            if pinned["round"] and pinned["ledgerRevision"] == goal.ledger_revision
            else 0
        )
    goal.runtime_state = state
    if limit_reached(goal):
        transition(goal, "budget_limited", "budget_exhausted")
    elif run.reason_code in {"forbidden", "context_access_changed", "source_access_denied"}:
        transition(goal, "blocked", "access_changed")
    elif state.get("failureRounds", 0) >= 3:
        transition(goal, "blocked", "repeated_failure")
    elif state.get("noProgressRounds", 0) >= 3:
        transition(goal, "blocked", "no_progress")


def latest(tx, sid):
    return tx.scalar(
        select(AgentRun)
        .where(AgentRun.session_id == sid)
        .order_by(AgentRun.ordinal.desc())
        .limit(1)
        .with_for_update()
    )


def act(store, context, sid, command):
    from compass_agent.runtime.commands import control_locked

    payload = {
        "kind": "goal_action",
        "sessionId": str(sid),
        **command.model_dump(mode="json", by_alias=True),
    }
    action = command.action
    with store.transaction(admission=action == "resume") as tx:
        old = store.command(tx, context, command.request_id, payload)
        session = tx.scalar(
            select(AgentSession)
            .where(AgentSession.id == sid, *owner_filter(context))
            .with_for_update()
        )
        if not session:
            raise ModelError("not_found", 404)
        if old:
            return old.response
        run = latest(tx, sid)
        goal = current(tx, sid)
        if (
            not goal
            or goal.revision != command.expected_revision
            or command.goal_id
            and command.goal_id != str(goal.id)
        ):
            raise ModelError("goal_stale_revision", 409)
        active = run and run.status not in TERMINAL
        auto = run and (run.config_snapshot.get("goal") or {}).get("round")
        control = None
        if action == "cancel":
            transition(goal, "canceled", "user_canceled")
            if active:
                control = "cancel"
        elif action == "resume" and goal.status in ("paused", "blocked"):
            if active and run.status != "paused":
                raise ModelError("goal_invalid_transition", 409)
            goal.runtime_state = {**goal.runtime_state, "failureRounds": 0, "noProgressRounds": 0}
            transition(goal, "active")
            if active:
                control = "resume"
        elif action == "interrupt" and goal.status == "paused" and active and auto:
            # 主动暂停后的修改可以结束已挂起的 Run，不能把它改成插话后自动恢复。
            control = "cancel"
        elif action in ("pause", "interrupt") and goal.status == "active":
            if action == "interrupt" and active and not auto:
                raise ModelError("goal_invalid_transition", 409)
            transition(
                goal, "paused", "user_interrupted" if action == "interrupt" else "user_paused"
            )
            if active and run.status != "cancelling":
                if action == "interrupt" or run.status in ("created", "waiting"):
                    control = "cancel"
                elif run.status == "running":
                    control = "pause"
        else:
            raise ModelError("goal_invalid_transition", 409)
        goal.revision += 1
        if control:
            control_locked(store, tx, session, run, control)
        receipt = {"runId": str(run.id) if active else None, "control": control}
        store.record_command(
            tx,
            context,
            command.request_id,
            "goal_action",
            payload,
            sid,
            run.id if active else None,
            receipt,
        )
        return receipt


def process(store, sid, gid):
    with store.transaction(admission=True) as tx:
        session = tx.scalar(
            select(AgentSession)
            .where(AgentSession.id == sid, AgentSession.deleted_at.is_(None))
            .with_for_update(skip_locked=True)
        )
        if not session:
            return
        run = latest(tx, sid)
        goal = tx.scalar(
            select(AgentGoal).where(AgentGoal.id == gid).with_for_update(skip_locked=True)
        )
        if (
            not goal
            or not run
            or run.status not in TERMINAL
            or run.public_view["run"]["status"] not in TERMINAL
        ):
            return
        if tx.scalar(
            select(AgentOutbox.id)
            .where(AgentOutbox.run_id == run.id, AgentOutbox.delivered_at.is_(None))
            .limit(1)
        ):
            return
        for finished in tx.scalars(
            select(AgentRun)
            .where(AgentRun.session_id == sid, AgentRun.ordinal > goal.last_settled_ordinal)
            .order_by(AgentRun.ordinal)
        ):
            settle(tx, goal, finished)
        if goal.status != "active" or (goal.retry_after and goal.retry_after > now()):
            return
        if limit_reached(goal):
            transition(goal, "budget_limited", "budget_exhausted")
            return
        number = goal.rounds_started + 1
        # 同一轮退回队列后，旧请求仍有取消回执。用上一轮序号区分再入队和并发重试。
        rid = uuid5(goal.id, f"round:{number}:{run.ordinal}")
        last = run.config_snapshot
        context = TrustedContext.model_validate(last["context"])
        if context.actor_user_id != session.owner_user_id or context.purpose != "chat":
            transition(goal, "blocked", "access_changed")
            return
        cmd = SessionSubmit.model_validate_json(
            json.dumps(
                {
                    "requestId": str(rid),
                    "sessionId": str(sid),
                    "question": f"继续推进目标 · 第 {number} 轮",
                    "selection": last["command"]["selection"],
                    "constraints": last["command"].get("constraints"),
                }
            )
        )
        try:
            with tx.begin_nested():
                store.submit_in_transaction(
                    tx,
                    cmd,
                    context,
                    goal_round=number,
                    run_environment=last.get("promptEnvironment"),
                )
        except ModelError as exc:
            if exc.status in {403, 404, 422}:
                transition(goal, "blocked", "access_changed")
            else:
                goal.retry_after = now() + timedelta(seconds=5)


def tick(store):
    # 先挑选需要处理的会话，避免等待审批、暂停的目标占满每次扫描的名额。
    n = (
        select(func.max(AgentRun.ordinal))
        .where(AgentRun.session_id == AgentGoal.session_id)
        .correlate(AgentGoal)
        .scalar_subquery()
    )
    pending = exists().where(AgentOutbox.run_id == AgentRun.id, AgentOutbox.delivered_at.is_(None))
    with store.transaction() as tx:
        candidates = tx.execute(
            select(AgentGoal.session_id, AgentGoal.id)
            .join(AgentRun, AgentRun.session_id == AgentGoal.session_id)
            .where(
                AgentRun.ordinal == n,
                AgentRun.status.in_(TERMINAL),
                ~pending,
                or_(
                    and_(
                        AgentGoal.status == "active",
                        or_(AgentGoal.retry_after.is_(None), AgentGoal.retry_after <= now()),
                    ),
                    and_(
                        AgentGoal.last_settled_ordinal < AgentRun.ordinal,
                        AgentRun.config_snapshot["goal"]["goalId"].as_string()
                        == cast(AgentGoal.id, String),
                    ),
                ),
            )
            .order_by(AgentGoal.updated_at)
            .limit(16)
        ).all()
    for sid, gid in candidates:
        try:
            process(store, sid, gid)
        except Exception:
            logger.exception("goal.process_failed", extra={"goal_id": str(gid)})
