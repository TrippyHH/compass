from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from compass_agent.models.entities import (
    AnalysisAttempt,
    AnalysisCheckpoint,
    AnalysisJob,
    AnalysisRunEvent,
)
from compass_agent.runtime.scheduler import JobScheduler
from compass_agent.runtime.store import DurableRunError, DurableRuns
from compass_agent.schemas import (
    AnalysisConstraints,
    AnalysisFileNone,
    RunCleanupUnconfirmed,
    RunCompleted,
    RunStepStarted,
    TenantScope,
    TrustedContext,
)
from compass_agent.settings import TenantRunLimits
from sqlalchemy import event, select
from sqlalchemy.orm import Session


def completed_result() -> RunCompleted:
    return RunCompleted(final_answer="分析完成", file=AnalysisFileNone())


def tenant_context() -> TrustedContext:
    return TrustedContext(
        actor_user_id=uuid4(),
        scope=TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4()),
        purpose="chat",
    )


def test_tenant_queue_and_slots_do_not_block_another_tenant(engine) -> None:
    tenant_a, tenant_b = tenant_context(), tenant_context()
    assert isinstance(tenant_a.scope, TenantScope)
    limits = {tenant_a.scope.tenant_id: TenantRunLimits(queue=2, concurrent=1)}
    durable, scheduler = DurableRuns(engine, limits=limits), JobScheduler(engine, limits=limits)

    def enqueue(context, run_id):
        return durable.start(
            context, run_id=run_id, request_id=uuid4(), question="租户隔离", dispatchable=True
        )

    first, waiting, overflow, other = uuid4(), uuid4(), uuid4(), uuid4()
    enqueue(tenant_a, first)
    enqueue(tenant_a, waiting)
    with pytest.raises(DurableRunError, match="too_many_runs"):
        enqueue(tenant_a, overflow)
    with pytest.raises(DurableRunError, match="not_found"):
        durable.get_status(tenant_a, overflow)
    a = scheduler.claim("worker-a", "boot-a")
    assert a is not None and a.run_id == first
    enqueue(tenant_b, other)
    b = scheduler.claim("worker-b", "boot-b")
    assert b is not None and b.run_id == other
    assert scheduler.claim("worker-c", "boot-c") is None
    assert scheduler.finish_result(a, completed_result())
    next_a = scheduler.claim("worker-c", "boot-c")
    assert next_a is not None and next_a.run_id == waiting


def test_unconfirmed_cleanup_keeps_tenant_slot(engine) -> None:
    ctx = tenant_context()
    assert isinstance(ctx.scope, TenantScope)
    limits = {ctx.scope.tenant_id: TenantRunLimits(concurrent=1)}
    durable, scheduler = DurableRuns(engine, limits=limits), JobScheduler(engine, limits=limits)
    for _ in range(2):
        durable.start(
            ctx, run_id=uuid4(), request_id=uuid4(), question="清理占槽", dispatchable=True
        )
    grant = scheduler.claim("first", "boot")
    assert grant is not None
    action_id = uuid4()
    assert scheduler.finish_result(
        grant, RunCleanupUnconfirmed(message="远端清理待确认", action_id=action_id)
    )
    manage = ctx.model_copy(update={"purpose": "manage"})
    assert durable.timeline(manage, grant.run_id, 0, 100).events[-1].action_id == action_id
    # 尝试在两小时前已结束，最近一小时的槽位应仍被完整占用。
    with Session(engine) as session, session.begin():
        attempt = session.get(AnalysisAttempt, grant.attempt_id)
        assert attempt is not None
        attempt.started_at = datetime.now(UTC) - timedelta(hours=3)
        attempt.ended_at = datetime.now(UTC) - timedelta(hours=2)
    usage = durable.workspace_usage(ctx.model_copy(update={"purpose": "manage"}), 1, 0)
    assert usage.occupied == 1
    assert usage.occupied_slot_seconds == pytest.approx(3600, abs=0.01)
    assert scheduler.claim("second", "boot") is None
    other = tenant_context()
    durable.start(other, run_id=uuid4(), request_id=uuid4(), question="其他租户", dispatchable=True)
    next_grant = scheduler.claim("second", "boot")
    assert next_grant is not None and next_grant.run_id != grant.run_id


def test_durable_acceptance_creates_one_claimable_job(engine) -> None:
    context = tenant_context()
    run_id = uuid4()
    durable = DurableRuns(engine)
    durable.start(
        context,
        run_id=run_id,
        request_id=uuid4(),
        question="查看经营表现",
        input_payload={"selection": {"mode": "auto"}, "constraints": {"plan": "auto"}},
        dispatchable=True,
        constraints=AnalysisConstraints(),
    )

    scheduler = JobScheduler(engine)
    grant = scheduler.claim("worker-a", "boot-a")

    assert grant is not None
    assert grant.run_id == run_id
    assert [(seq, data["type"]) for seq, data in durable.events_after(context, run_id, 0)] == [
        (1, "run.started")
    ]
    assert grant.epoch == 1
    assert grant.question == "查看经营表现"
    assert grant.input_payload["selection"] == {"mode": "auto"}
    assert grant.trusted_context["actor_user_id"] == str(context.actor_user_id)
    assert isinstance(context.scope, TenantScope)
    assert grant.trusted_context["scope"]["tenant_id"] == str(context.scope.tenant_id)
    assert scheduler.claim("worker-b", "boot-b") is None
    assert scheduler.heartbeat(grant) is not None


def test_synchronous_run_job_is_not_available_to_worker(engine) -> None:
    DurableRuns(engine).start(
        tenant_context(),
        run_id=uuid4(),
        request_id=uuid4(),
        question="保持现有同步执行所有权",
    )

    assert JobScheduler(engine).claim("worker-a", "boot-a") is None


def test_cancel_running_prevents_late_success_from_becoming_final_answer(engine) -> None:
    context = tenant_context()
    run_id = uuid4()
    durable = DurableRuns(engine)
    durable.start(
        context,
        run_id=run_id,
        request_id=uuid4(),
        question="执行中的任务",
        dispatchable=True,
        constraints=AnalysisConstraints(),
    )
    scheduler = JobScheduler(engine)
    grant = scheduler.claim("worker-a", "boot-a")
    assert grant is not None
    assert durable.request_cancel(context, run_id)
    assert durable.request_cancel(context, run_id)
    assert durable.get_status(context, run_id).status == "cancelling"
    assert scheduler.heartbeat(grant) is not None
    assert scheduler.finish_result(
        grant, RunCompleted(final_answer="迟到的回答", file=AnalysisFileNone())
    )
    status = durable.get_status(context, run_id)
    assert status.status == "canceled"
    assert status.result is not None and status.result.status == "canceled"
    assert [payload["type"] for _, payload in durable.events_after(context, run_id, 0)] == [
        "run.started",
        "run.finished",
    ]


def test_expired_lease_is_fenced_by_new_epoch(engine) -> None:
    context = tenant_context()
    run_id = uuid4()
    DurableRuns(engine).start(
        context,
        run_id=run_id,
        request_id=uuid4(),
        question="核对渠道销售",
        dispatchable=True,
    )
    scheduler = JobScheduler(engine)
    stale = scheduler.claim("worker-old", "boot-old")
    assert stale is not None

    # 直接推进数据库到期时刻，避免用真实等待掩盖租约边界行为。
    with Session(engine) as session, session.begin():
        job = session.scalar(select(AnalysisJob).where(AnalysisJob.run_id == run_id))
        assert job is not None
        job.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)

    current = scheduler.claim("worker-new", "boot-new")

    assert current is not None
    assert current.epoch == stale.epoch + 1
    assert scheduler.heartbeat(stale) is None
    assert scheduler.heartbeat(current) is not None
    assert scheduler.finish_result(stale, completed_result()) is False
    assert scheduler.finish_result(current, completed_result()) is True


def test_heartbeat_checks_expiry_after_reading_locked_job(engine, monkeypatch) -> None:
    DurableRuns(engine).start(
        tenant_context(),
        run_id=uuid4(),
        request_id=uuid4(),
        question="续租等待锁",
        dispatchable=True,
    )
    scheduler = JobScheduler(engine)
    grant = scheduler.claim("worker-a", "boot-a")
    assert grant is not None
    now = grant.expires_at - timedelta(seconds=1)
    monkeypatch.setattr(scheduler, "_now", lambda _: now)

    def simulate_wait(_conn, _cursor, statement, *_args) -> None:
        nonlocal now
        if "FROM analysis_job" in statement:
            now = grant.expires_at

    # SQLite 不模拟真实行锁，这里只验证读 Job 与取时钟的顺序。
    event.listen(engine, "after_cursor_execute", simulate_wait)
    try:
        assert scheduler.heartbeat(grant) is None
    finally:
        event.remove(engine, "after_cursor_execute", simulate_wait)


def test_checkpoint_and_event_advance_are_atomic_and_epoch_fenced(engine) -> None:
    context = tenant_context()
    run_id = uuid4()
    DurableRuns(engine).start(
        context,
        run_id=run_id,
        request_id=uuid4(),
        question="保存可恢复执行进度",
        dispatchable=True,
    )
    scheduler = JobScheduler(engine)
    old_grant = scheduler.claim("worker-old", "boot-old")
    assert old_grant is not None
    event = RunStepStarted(step_id=uuid4(), index=1)

    assert scheduler.advance(
        old_grant, event, {"schema_version": 1, "step": 1}, expected_version=0
    ) == (1, 1)

    with Session(engine) as session, session.begin():
        job = session.scalar(select(AnalysisJob).where(AnalysisJob.run_id == run_id))
        assert job is not None
        job.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)

    current_grant = scheduler.claim("worker-new", "boot-new")
    assert current_grant is not None
    assert current_grant.epoch == old_grant.epoch + 1
    assert current_grant.checkpoint == {"schema_version": 1, "step": 1}
    assert current_grant.checkpoint_version == 1
    assert (
        scheduler.advance(old_grant, event, {"schema_version": 1, "step": 2}, expected_version=1)
        is None
    )
    assert scheduler.advance(
        current_grant, event, {"schema_version": 1, "step": 2}, expected_version=1
    ) == (2, 2)
    # 网络超时后重复提交同一推进不能制造重复事件。
    assert (
        scheduler.advance(
            current_grant, event, {"schema_version": 1, "step": 2}, expected_version=1
        )
        is None
    )
    assert scheduler.finish_result(old_grant, completed_result()) is False
    assert scheduler.finish_result(current_grant, completed_result()) is True

    with Session(engine) as session:
        checkpoints = list(
            session.scalars(
                select(AnalysisCheckpoint)
                .where(AnalysisCheckpoint.run_id == run_id)
                .order_by(AnalysisCheckpoint.version)
            )
        )
        events = list(
            session.scalars(
                select(AnalysisRunEvent)
                .where(AnalysisRunEvent.run_id == run_id)
                .order_by(AnalysisRunEvent.seq)
            )
        )
        attempts = list(
            session.scalars(
                select(AnalysisAttempt)
                .where(AnalysisAttempt.run_id == run_id)
                .order_by(AnalysisAttempt.attempt_no)
            )
        )

    assert [(item.version, item.event_seq, item.state["step"]) for item in checkpoints] == [
        (1, 1, 1),
        (2, 2, 2),
    ]
    assert [item.seq for item in events] == [1, 2, 3, 4]
    assert [item.event_type for item in events[2:]] == ["finalAnswer.started", "run.finished"]
    assert [item.status for item in attempts] == ["lease_lost", "completed"]


def test_run_events_have_durable_ordered_owner_scoped_cursor(engine) -> None:
    context = tenant_context()
    run_id = uuid4()
    durable = DurableRuns(engine)
    durable.start(
        context,
        run_id=run_id,
        request_id=uuid4(),
        question="查看经营表现",
    )
    first = durable.append_event(
        run_id, SimpleNamespace(model_dump=lambda **_: {"type": "step.started", "index": 1})
    )
    second = durable.append_event(
        run_id,
        SimpleNamespace(
            model_dump=lambda **_: {
                "type": "tool.started",
                "step_id": "step-1",
                "tool_call_id": "call-1",
                "tool_name": "retail_sql",
                "summary": "查询渠道汇总",
                "arguments": "SELECT secret_column",
            }
        ),
    )

    assert (first, second) == (1, 2)
    assert durable.events_after(context, run_id, 1) == [
        (
            2,
            {
                "type": "tool.started",
                "step_id": "step-1",
                "tool_call_id": "call-1",
                "tool_name": "retail_sql",
                "summary": "查询渠道汇总",
                "arguments": "",
            },
        )
    ]
    with pytest.raises(DurableRunError) as error:
        durable.events_after(tenant_context(), run_id, 0)
    assert error.value.code == "not_found"
