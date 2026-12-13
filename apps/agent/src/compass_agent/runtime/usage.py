"""从 Agent 权威表读取运行与模型用量，聚合范围限于授权工作区。"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from compass_agent.models.entities import (
    AnalysisAttempt,
    AnalysisJob,
    AnalysisRun,
    AnalysisSession,
    ModelCall,
)
from compass_agent.runtime.queue_limits import DEFAULT_LIMITS, LEASED
from compass_agent.schemas import RunUsageView
from compass_agent.settings import TenantRunLimits
from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session


def read_workspace_usage(
    session: Session,
    *,
    tenant_id: UUID,
    workspace_id: UUID,
    limits: TenantRunLimits = DEFAULT_LIMITS,
    window_hours: int,
    micros_per_1k_tokens: int,
) -> RunUsageView:
    now = datetime.now(UTC)
    start = now - timedelta(hours=window_hours)
    owned = (
        select(AnalysisRun.run_id, AnalysisRun.created_at, AnalysisRun.status)
        .join(AnalysisSession, AnalysisSession.session_id == AnalysisRun.session_id)
        .where(
            AnalysisSession.tenant_id == tenant_id,
            AnalysisSession.workspace_id == workspace_id,
        )
        .subquery()
    )
    job_scope = (
        select(AnalysisJob.status, owned.c.status.label("run_status"))
        .join(owned, owned.c.run_id == AnalysisJob.run_id)
        .where(AnalysisJob.dispatchable.is_(True))
        .subquery()
    )
    queued, occupied, waiting = session.execute(
        select(
            func.count().filter(job_scope.c.status == "ready"),
            func.count().filter(job_scope.c.status.in_(LEASED)),
            func.count().filter(job_scope.c.run_status == "waiting"),
        ).select_from(job_scope)
    ).one()
    sqlite = session.get_bind().dialect.name == "sqlite"

    def seconds(later, earlier):
        if sqlite:
            return (func.julianday(later) - func.julianday(earlier)) * 86400
        return func.extract("epoch", later - earlier)

    count, avg_wait = session.execute(
        select(
            func.count(),
            func.avg(seconds(AnalysisAttempt.started_at, owned.c.created_at)),
        )
        .join(owned, owned.c.run_id == AnalysisAttempt.run_id)
        .where(
            AnalysisAttempt.attempt_no == 1,
            AnalysisAttempt.started_at >= start,
            AnalysisAttempt.started_at <= now,
        )
    ).one()

    # 只计入观察窗口内的 Attempt 占槽时间。失联槽位持续占用到接管。
    interval_start = case(
        (AnalysisAttempt.started_at < start, start), else_=AnalysisAttempt.started_at
    )
    interval_end = case(
        # 尝试可以先结束，未确认清理的租户槽仍由当前 epoch 持有。
        (
            and_(AnalysisJob.status == "reclaiming", AnalysisJob.epoch == AnalysisAttempt.epoch),
            now,
        ),
        (
            and_(AnalysisAttempt.ended_at.is_not(None), AnalysisAttempt.ended_at < now),
            AnalysisAttempt.ended_at,
        ),
        else_=now,
    )
    slot_seconds = session.scalar(
        select(func.sum(seconds(interval_end, interval_start)))
        .select_from(AnalysisAttempt)
        .join(AnalysisJob, AnalysisJob.run_id == AnalysisAttempt.run_id)
        .join(owned, owned.c.run_id == AnalysisAttempt.run_id)
        .where(
            AnalysisAttempt.started_at < now,
            interval_end > start,
        )
    )
    inputs = ModelCall.usage["input_tokens"].as_integer()
    outputs = ModelCall.usage["output_tokens"].as_integer()
    known = and_(inputs.is_not(None), outputs.is_not(None))
    calls, tokens, measured_calls = session.execute(
        select(
            func.count(),
            func.coalesce(func.sum(inputs + outputs).filter(known), 0),
            func.count().filter(known),
        )
        .select_from(ModelCall)
        .where(
            ModelCall.tenant_id == tenant_id,
            ModelCall.workspace_id == workspace_id,
            ModelCall.purpose == "chat",
            ModelCall.started_at >= start,
            ModelCall.started_at <= now,
        )
    ).one()
    return RunUsageView(
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        window_start=start,
        sampled_at=now,
        queued=queued,
        occupied=occupied,
        waiting=waiting,
        tenant_queue_limit=limits.queue,
        tenant_concurrent_limit=limits.concurrent,
        first_claim_count=count,
        first_claim_mean_wait_ms=max(0, float(avg_wait) * 1000) if avg_wait is not None else None,
        occupied_slot_seconds=max(0, float(slot_seconds or 0)),
        model_calls=calls,
        known_tokens=tokens,
        unknown_usage_calls=calls - measured_calls,
        estimated_cost_micros=(
            tokens * micros_per_1k_tokens // 1000 if micros_per_1k_tokens > 0 else None
        ),
    )
