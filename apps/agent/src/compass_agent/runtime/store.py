"""Durable projection for analysis sessions, messages, runs and HITL waits.

This is the minimal PostgreSQL-backed store for lesson 19. It deliberately does
not claim Redis Streams, full checkpoints or resume; those remain explicit
follow-up boundaries.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal, cast
from uuid import UUID, uuid4

from compass_agent.models.entities import (
    AnalysisAttempt,
    AnalysisJob,
    AnalysisMessage,
    AnalysisRun,
    AnalysisRunEvent,
    AnalysisSession,
    AnalysisWait,
)
from compass_agent.runtime.queue_limits import DEFAULT_LIMITS, count_jobs, lock_tenant
from compass_agent.runtime.usage import read_workspace_usage
from compass_agent.schemas import (
    AnalysisConstraints,
    AnalysisMessageView,
    AnalysisRunStatus,
    AnalysisRunView,
    AnalysisSessionDetail,
    AnalysisSessionView,
    RunCanceled,
    RunDecisionView,
    RunFinished,
    RunStarted,
    RunTimelineAttempt,
    RunTimelineEvent,
    RunTimelineView,
    RunUsageView,
    TenantScope,
    TrustedContext,
)
from compass_agent.settings import TenantRunLimits
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

WAIT_TTL = timedelta(minutes=30)
MAX_EVENTS = 500
MAX_SESSIONS = 50


class DurableRunError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or "持久运行记录操作失败。"
        super().__init__(code)


def _scope(context: TrustedContext) -> tuple[UUID, UUID, UUID]:
    scope = context.scope
    if not isinstance(scope, TenantScope):
        raise DurableRunError("forbidden", "需要租户与工作区范围。")
    return scope.tenant_id, scope.workspace_id, context.actor_user_id


def _dump(value) -> dict | None:
    if value is None:
        return None
    return value.model_dump(mode="json")


def _visible_event(payload: dict) -> dict:
    """历史、实时和游标流共用字段白名单，工具输入/输出默认不出站。"""
    event_type = payload.get("type")
    if not isinstance(event_type, str):
        raise ValueError("event type is missing from user projection")
    allowed: dict[str, set[str]] = {
        "run.started": {
            "type",
            "status",
            "session_id",
            "model",
            "tools_enabled",
            "plan_mode",
            "max_steps",
            "timeout_seconds",
        },
        "finalAnswer.started": {"type"},
        "step.started": {"type", "step_id", "index"},
        "plan.updated": {"type", "accepted", "version", "plan", "message"},
        "verification.finished": {
            "type",
            "target",
            "status",
            "layer",
            "reason_code",
        },
        "budget.updated": {"type", "budget"},
        "execution.node": {
            "type",
            "id",
            "revision",
            "parent_id",
            "kind",
            "status",
            "title",
            "summary",
            "started_at_ms",
            "ended_at_ms",
            "workflow",
            "subagent",
            "scheduling",
            "depends_on",
        },
        "tool.started": {
            "type",
            "step_id",
            "tool_call_id",
            "tool_name",
            "summary",
            "arguments",
        },
        "tool.finished": {
            "type",
            "step_id",
            "tool_call_id",
            "status",
            "summary",
            "error_code",
            "preview",
        },
        "run.finished": {"type", "result"},
    }
    fields = allowed.get(event_type)
    if fields is None:
        raise ValueError("event type is not approved for user projection")
    visible = {key: value for key, value in payload.items() if key in fields}
    if event_type == "tool.started":
        visible["arguments"] = ""
    elif event_type == "tool.finished":
        visible["preview"] = ""
    elif event_type == "execution.node":
        visible.pop("workflow", None)
        visible.pop("subagent", None)
        visible.pop("scheduling", None)
    return visible


project_user_event = _visible_event


class DurableRuns:
    def __init__(self, engine, *, limits: dict[UUID, TenantRunLimits] | None = None) -> None:
        self.engine = engine
        self.limits = limits or {}

    def _check_queue_capacity(self, session: Session, tenant_id: UUID) -> None:
        if (
            count_jobs(session, tenant_id, ("ready",))
            >= self.limits.get(tenant_id, DEFAULT_LIMITS).queue
        ):
            raise DurableRunError("too_many_runs", "当前租户待执行队列已满，请稍后重试。")

    def _session(self) -> Session:
        return Session(self.engine)

    def append_event(self, run_id: UUID, event) -> int:
        """锁定 Run 后分配序号，避免并发写入出现重复或倒序游标。"""
        with self._session() as session, session.begin():
            run = session.scalar(
                select(AnalysisRun).where(AnalysisRun.run_id == run_id).with_for_update()
            )
            if run is None:
                raise DurableRunError("not_found", "未找到该运行。")
            last = session.scalar(
                select(func.max(AnalysisRunEvent.seq)).where(AnalysisRunEvent.run_id == run_id)
            )
            seq = (last or 0) + 1
            payload = event.model_dump(mode="json")
            session.add(
                AnalysisRunEvent(
                    event_id=uuid4(),
                    run_id=run_id,
                    seq=seq,
                    event_type=payload.get("type", "unknown"),
                    payload=payload,
                    created_at=datetime.now(UTC),
                )
            )
        return seq

    def events_after(
        self, context: TrustedContext, run_id: UUID, after: int, limit: int = 200
    ) -> list[tuple[int, dict]]:
        """只返回当前 Run 所有者游标之后的已提交事件。"""
        tenant_id, workspace_id, owner_id = _scope(context)
        with self._session() as session:
            authorized = session.scalar(
                select(AnalysisRun.run_id)
                .join(AnalysisSession, AnalysisSession.session_id == AnalysisRun.session_id)
                .where(
                    AnalysisRun.run_id == run_id,
                    AnalysisSession.tenant_id == tenant_id,
                    AnalysisSession.workspace_id == workspace_id,
                    AnalysisSession.owner_user_id == owner_id,
                )
            )
            if authorized is None:
                raise DurableRunError("not_found", "未找到该运行。")
            rows = session.execute(
                select(AnalysisRunEvent.seq, AnalysisRunEvent.payload)
                .where(AnalysisRunEvent.run_id == run_id, AnalysisRunEvent.seq > after)
                .order_by(AnalysisRunEvent.seq)
                .limit(max(1, min(limit, 500)))
            ).all()
            visible = [(row.seq, _visible_event(row.payload)) for row in rows]
            return visible

    def workspace_usage(
        self, context: TrustedContext, window_hours: int, micros_per_1k_tokens: int
    ) -> RunUsageView:
        tenant_id, workspace_id, _ = _scope(context)
        if context.purpose != "manage":
            raise DurableRunError("forbidden", "需要运行诊断权限。")
        with self._session() as session:
            return read_workspace_usage(
                session,
                tenant_id=tenant_id,
                workspace_id=workspace_id,
                limits=self.limits.get(tenant_id, DEFAULT_LIMITS),
                window_hours=window_hours,
                micros_per_1k_tokens=micros_per_1k_tokens,
            )

    def timeline(
        self, context: TrustedContext, run_id: UUID, after: int, limit: int
    ) -> RunTimelineView:
        """运维查询限可信管理上下文和工作区，只返回固定关联字段。"""
        tenant_id, workspace_id, _ = _scope(context)
        if context.purpose != "manage":
            raise DurableRunError("forbidden", "需要运行诊断权限。")
        with self._session() as session:
            run = session.scalar(
                select(AnalysisRun)
                .join(AnalysisSession, AnalysisSession.session_id == AnalysisRun.session_id)
                .where(
                    AnalysisRun.run_id == run_id,
                    AnalysisSession.tenant_id == tenant_id,
                    AnalysisSession.workspace_id == workspace_id,
                )
            )
            if run is None:
                raise DurableRunError("not_found", "未找到该运行。")
            attempts: list[RunTimelineAttempt] = []
            for item in session.scalars(
                select(AnalysisAttempt)
                .where(AnalysisAttempt.run_id == run_id)
                .order_by(AnalysisAttempt.attempt_no)
            ):
                reason: Literal["initial", "lease_takeover", "resumed"] = "initial"
                if attempts:
                    reason = "lease_takeover" if attempts[-1].status == "lease_lost" else "resumed"
                attempts.append(
                    RunTimelineAttempt(
                        attempt_id=item.attempt_id,
                        epoch=item.epoch,
                        status=item.status,
                        reason=reason,
                        started_at=item.started_at,
                        ended_at=item.ended_at,
                        error_code=item.error_code,
                    )
                )
            events: list[RunTimelineEvent] = []
            for event in session.scalars(
                select(AnalysisRunEvent)
                .where(AnalysisRunEvent.run_id == run_id, AnalysisRunEvent.seq > after)
                .order_by(AnalysisRunEvent.seq)
                .limit(limit)
            ):
                data = event.payload
                outcome = data.get("result", {}) if event.event_type == "run.finished" else data
                # 不复用用户正文投影，避免诊断接口泄漏答案、工具参数和预览。
                events.append(
                    RunTimelineEvent(
                        seq=event.seq,
                        type=event.event_type,
                        recorded_at=event.created_at,
                        attempt_id=data.get("_attempt_id"),
                        trace_id=data.get("_trace_id"),
                        model_call_id=data.get("model_call_id"),
                        step_id=data.get("step_id"),
                        tool_call_id=data.get("tool_call_id"),
                        node_id=data.get("id") if event.event_type == "execution.node" else None,
                        parent_node_id=data.get("parent_id"),
                        status=outcome.get("status"),
                        action_id=outcome.get("action_id")
                        if event.event_type == "run.finished"
                        else None,
                        error_code=outcome.get("error_code"),
                    )
                )
            return RunTimelineView(
                run_id=run_id,
                request_id=run.request_id,
                accepted_at=run.created_at,
                status=run.status,
                next_cursor=events[-1].seq if events else after,
                attempts=attempts,
                events=events,
            )

    def stream_state(self, context: TrustedContext, run_id: UUID) -> tuple[UUID, str]:
        """鉴权读取 SSE 所需的请求编号与当前状态。"""
        tenant_id, workspace_id, owner_id = _scope(context)
        with self._session() as session:
            row = session.execute(
                select(AnalysisRun.request_id, AnalysisRun.status)
                .join(AnalysisSession, AnalysisSession.session_id == AnalysisRun.session_id)
                .where(
                    AnalysisRun.run_id == run_id,
                    AnalysisSession.tenant_id == tenant_id,
                    AnalysisSession.workspace_id == workspace_id,
                    AnalysisSession.owner_user_id == owner_id,
                )
            ).one_or_none()
            if row is None:
                raise DurableRunError("not_found", "未找到该运行。")
            return row.request_id, row.status

    def replay_state(self, context: TrustedContext, run_id: UUID) -> tuple[UUID, str, dict | None]:
        """供重试连接判断 Run 是否已结束，并在事件缺失时读取最终快照。"""
        tenant_id, workspace_id, owner_id = _scope(context)
        with self._session() as session:
            row = session.execute(
                select(AnalysisRun.request_id, AnalysisRun.status, AnalysisRun.result)
                .join(AnalysisSession, AnalysisSession.session_id == AnalysisRun.session_id)
                .where(
                    AnalysisRun.run_id == run_id,
                    AnalysisSession.tenant_id == tenant_id,
                    AnalysisSession.workspace_id == workspace_id,
                    AnalysisSession.owner_user_id == owner_id,
                )
            ).one_or_none()
            if row is None:
                raise DurableRunError("not_found", "未找到该运行。")
            return row.request_id, row.status, row.result

    def _owned_run(self, context: TrustedContext, run_id: UUID):
        tenant_id, workspace_id, owner_id = _scope(context)
        return (
            select(AnalysisRun, AnalysisJob)
            .join(AnalysisSession, AnalysisSession.session_id == AnalysisRun.session_id)
            .outerjoin(AnalysisJob, AnalysisJob.run_id == AnalysisRun.run_id)
            .where(
                AnalysisRun.run_id == run_id,
                AnalysisSession.tenant_id == tenant_id,
                AnalysisSession.workspace_id == workspace_id,
                AnalysisSession.owner_user_id == owner_id,
            )
        )

    def get_status(self, context: TrustedContext, run_id: UUID) -> AnalysisRunStatus:
        with self._session() as session:
            row = session.execute(self._owned_run(context, run_id)).one_or_none()
            if row is None:
                raise DurableRunError("not_found", "未找到该运行。")
            run, job = row
            status = run.status
            if status == "running" and job and job.dispatchable and job.status == "ready":
                status = "queued"
            return AnalysisRunStatus.model_validate(
                {
                    "run_id": run_id,
                    "request_id": run.request_id,
                    "status": status,
                    "result": run.result,
                }
            )

    def request_cancel(self, context: TrustedContext, run_id: UUID) -> bool:
        """持久受理取消，与领取和终态提交竞争同一 Job 行锁。"""
        with self._session() as session, session.begin():
            row = session.execute(self._owned_run(context, run_id)).one_or_none()
            if row is None:
                raise DurableRunError("not_found", "未找到该运行。")
            _, candidate = row
            if candidate is None or not candidate.dispatchable:
                return False
            job = session.scalar(
                select(AnalysisJob)
                .where(AnalysisJob.job_id == candidate.job_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if job is None or job.status not in {"ready", "leased", "reclaiming", "blocked"}:
                return False
            # 先锁 Job，再锁 Run，与 Worker 推进使用同一加锁顺序。
            run = session.scalar(
                select(AnalysisRun)
                .where(AnalysisRun.run_id == run_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if run is None or run.status not in {"running", "cancelling", "waiting"}:
                return False
            if run.status == "cancelling":
                return True
            now = datetime.now(UTC)
            if job.status in {"leased", "reclaiming"}:
                # 当前执行者观察到意图后停止派发，并以有效 Lease 提交清理结果。
                run.status = "cancelling"
                run.updated_at = now
                return True
            result = RunCanceled(reason="user")
            last_seq = session.scalar(
                select(func.max(AnalysisRunEvent.seq)).where(AnalysisRunEvent.run_id == run_id)
            )
            session.add(
                AnalysisRunEvent(
                    event_id=uuid4(),
                    run_id=run_id,
                    seq=(last_seq or 0) + 1,
                    event_type="run.finished",
                    payload=RunFinished(result=result).model_dump(mode="json"),
                    created_at=now,
                )
            )
            run.status = "canceled"
            run.result = result.model_dump(mode="json")
            run.updated_at = now
            job.status = "canceled"
            job.updated_at = now
            return True

    def find_request(
        self,
        context: TrustedContext,
        request_id: UUID,
        *,
        question: str,
        session_id: UUID | None,
        input_payload: dict,
    ) -> tuple[UUID, UUID] | None:
        """按幂等键复用相同请求；请求内容不同则拒绝误用同一编号。"""
        tenant_id, workspace_id, owner_id = _scope(context)
        with self._session() as session:
            row = session.execute(
                select(AnalysisRun, AnalysisSession, AnalysisJob)
                .join(AnalysisSession, AnalysisSession.session_id == AnalysisRun.session_id)
                .join(AnalysisJob, AnalysisJob.run_id == AnalysisRun.run_id)
                .where(AnalysisRun.request_id == request_id)
            ).one_or_none()
            if row is None:
                return None
            run, analysis, job = row
            if (
                analysis.tenant_id != tenant_id
                or analysis.workspace_id != workspace_id
                or analysis.owner_user_id != owner_id
            ):
                raise DurableRunError("request_conflict", "请求编号已被其他会话使用。")
            saved_input = {k: v for k, v in job.input_payload.items() if k != "_execution_history"}
            if run.question != question or saved_input != {
                **input_payload,
                "_requested_session_id": str(session_id) if session_id else None,
            }:
                raise DurableRunError("request_conflict", "请求编号已用于不同的分析输入。")
            return run.run_id, analysis.session_id

    def start(
        self,
        context: TrustedContext,
        *,
        run_id: UUID,
        request_id: UUID,
        question: str,
        session_id: UUID | None = None,
        input_payload: dict | None = None,
        dispatchable: bool = False,
        constraints: AnalysisConstraints | None = None,
    ) -> UUID:
        tenant_id, workspace_id, owner_id = _scope(context)
        with self._session() as session:
            if dispatchable:
                lock_tenant(session, tenant_id)
            existing = session.scalar(
                select(AnalysisRun).where(AnalysisRun.request_id == request_id)
            )
            if existing is not None:
                owner = session.get(AnalysisSession, existing.session_id)
                if (
                    owner is None
                    or owner.tenant_id != tenant_id
                    or owner.workspace_id != workspace_id
                    or owner.owner_user_id != owner_id
                ):
                    raise DurableRunError("request_conflict", "请求编号已被其他会话使用。")
                # 由请求入口核对原始输入，并订阅已存在的 Run。
                raise DurableRunError("request_conflict", "请求已受理，请从历史会话查看。")
            if dispatchable:
                self._check_queue_capacity(session, tenant_id)
            if session_id is not None:
                analysis = session.scalar(
                    select(AnalysisSession)
                    .where(
                        AnalysisSession.session_id == session_id,
                        AnalysisSession.tenant_id == tenant_id,
                        AnalysisSession.workspace_id == workspace_id,
                        AnalysisSession.owner_user_id == owner_id,
                    )
                    .with_for_update()
                )
                if analysis is None:
                    raise DurableRunError("not_found", "未找到可继续的分析会话。")
                last = session.scalar(
                    select(AnalysisMessage.sequence)
                    .where(AnalysisMessage.session_id == session_id)
                    .order_by(AnalysisMessage.sequence.desc())
                    .limit(1)
                )
                sequence = (last or 0) + 1
                analysis.updated_at = datetime.now(UTC)
            else:
                title = question.strip().replace("\n", " ")[:40] or "未命名分析"
                analysis = AnalysisSession(
                    session_id=uuid4(),
                    tenant_id=tenant_id,
                    workspace_id=workspace_id,
                    owner_user_id=owner_id,
                    title=title,
                    status="active",
                    created_at=datetime.now(UTC),
                    updated_at=datetime.now(UTC),
                )
                session.add(analysis)
                session.flush()
                sequence = 1
            session.add(
                AnalysisMessage(
                    message_id=uuid4(),
                    session_id=analysis.session_id,
                    role="user",
                    content=question,
                    sequence=sequence,
                    meta={},
                    created_at=datetime.now(UTC),
                )
            )
            session.add(
                AnalysisRun(
                    run_id=run_id,
                    session_id=analysis.session_id,
                    request_id=request_id,
                    question=question,
                    status="running",
                    result=None,
                    events=[],
                    created_at=datetime.now(UTC),
                    updated_at=datetime.now(UTC),
                )
            )
            # Run 与可调度 Job 同事务提交，避免出现“已受理却无任务”或幽灵任务。
            # 先落 Run 行但不提交，保证 Job 外键在同一事务中可见。
            try:
                session.flush()
                session.add(
                    AnalysisJob(
                        job_id=uuid4(),
                        run_id=run_id,
                        tenant_id=tenant_id,
                        status="ready",
                        input_payload={
                            **(input_payload or {}),
                            "_requested_session_id": str(session_id) if session_id else None,
                        },
                        dispatchable=dispatchable,
                        available_at=datetime.now(UTC),
                        epoch=0,
                        attempts=0,
                        created_at=datetime.now(UTC),
                        updated_at=datetime.now(UTC),
                    )
                )
                if constraints is not None:
                    # 首个游标和 Job 同时可见，Worker 领取时事件流已经可以从 1 开始。
                    started = RunStarted(
                        session_id=analysis.session_id,
                        plan_mode=constraints.plan,
                        max_steps=constraints.max_steps,
                        timeout_seconds=constraints.timeout_seconds,
                    )
                    session.add(
                        AnalysisRunEvent(
                            event_id=uuid4(),
                            run_id=run_id,
                            seq=1,
                            event_type=started.type,
                            payload=started.model_dump(mode="json"),
                            created_at=datetime.now(UTC),
                        )
                    )
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise DurableRunError("request_conflict", "请求编号已被使用。") from exc
            return analysis.session_id

    def history(self, context: TrustedContext, session_id: UUID) -> list[tuple[str, str]]:
        tenant_id, workspace_id, owner_id = _scope(context)
        with self._session() as session:
            analysis = session.scalar(
                select(AnalysisSession).where(
                    AnalysisSession.session_id == session_id,
                    AnalysisSession.tenant_id == tenant_id,
                    AnalysisSession.workspace_id == workspace_id,
                    AnalysisSession.owner_user_id == owner_id,
                )
            )
            if analysis is None:
                raise DurableRunError("not_found", "未找到该分析会话。")
            rows = list(
                session.scalars(
                    select(AnalysisMessage)
                    .where(AnalysisMessage.session_id == session_id)
                    .order_by(AnalysisMessage.sequence)
                )
            )
            pairs: list[tuple[str, str]] = []
            question: str | None = None
            for item in rows:
                if item.role == "user":
                    question = item.content
                elif question is not None:
                    pairs.append((question, item.content))
                    question = None
            return pairs

    def finish(self, run_id: UUID, result, events: list) -> None:
        with self._session() as session:
            run = session.get(AnalysisRun, run_id)
            if run is None:
                return
            if run.status not in {"running", "cancelling"}:
                return
            payload = _dump(result)
            result_status = getattr(result, "status", "failed")
            run.status = {
                "handoff": "paused",
                "cleanup_unconfirmed": "failed",
            }.get(result_status, result_status)
            run.result = payload
            run.events = [event.model_dump(mode="json") for event in events[-MAX_EVENTS:]]
            run.updated_at = datetime.now(UTC)
            last_seq = session.scalar(
                select(func.max(AnalysisRunEvent.seq)).where(AnalysisRunEvent.run_id == run_id)
            )
            session.add(
                AnalysisRunEvent(
                    event_id=uuid4(),
                    run_id=run_id,
                    seq=(last_seq or 0) + 1,
                    event_type="run.finished",
                    payload={"type": "run.finished", "result": payload or {}},
                    created_at=datetime.now(UTC),
                )
            )
            job = session.scalar(select(AnalysisJob).where(AnalysisJob.run_id == run_id))
            if job is not None:
                # 当前同步入口仍负责执行；终态同步关闭其调度记录，避免遗留可领取任务。
                job.status = "blocked" if run.status == "waiting" else "done"
                job.worker_id = None
                job.boot_id = None
                job.lease_token = None
                job.lease_expires_at = None
                job.updated_at = datetime.now(UTC)
            analysis = session.get(AnalysisSession, run.session_id)
            if analysis is not None:
                analysis.updated_at = datetime.now(UTC)
            if getattr(result, "status", "") == "completed":
                last = session.scalar(
                    select(AnalysisMessage.sequence)
                    .where(AnalysisMessage.session_id == run.session_id)
                    .order_by(AnalysisMessage.sequence.desc())
                    .limit(1)
                )
                session.add(
                    AnalysisMessage(
                        message_id=uuid4(),
                        session_id=run.session_id,
                        role="assistant",
                        content=getattr(result, "final_answer", "") or "",
                        sequence=(last or 0) + 1,
                        meta={"run_id": str(run_id)},
                        created_at=datetime.now(UTC),
                    )
                )
            if getattr(result, "status", "") == "waiting":
                wait_id = getattr(result, "wait_id", None)
                if wait_id is not None:
                    existing = session.scalar(
                        select(AnalysisWait).where(AnalysisWait.run_id == run_id)
                    )
                    if existing is None:
                        session.add(
                            AnalysisWait(
                                wait_id=wait_id,
                                run_id=run_id,
                                status="pending",
                                proposal=_dump(getattr(result, "proposal", None)),
                                approval=_dump(getattr(result, "approval", None)),
                                message=getattr(result, "message", "")[:400],
                                expires_at=datetime.now(UTC) + WAIT_TTL,
                            )
                        )
            session.commit()

    def list_sessions(self, context: TrustedContext) -> list[AnalysisSessionView]:
        tenant_id, workspace_id, owner_id = _scope(context)
        with self._session() as session:
            rows = list(
                session.scalars(
                    select(AnalysisSession)
                    .where(
                        AnalysisSession.tenant_id == tenant_id,
                        AnalysisSession.workspace_id == workspace_id,
                        AnalysisSession.owner_user_id == owner_id,
                        AnalysisSession.status == "active",
                    )
                    .order_by(AnalysisSession.updated_at.desc())
                    .limit(MAX_SESSIONS)
                )
            )
            result = []
            for item in rows:
                last_run = session.scalar(
                    select(AnalysisRun)
                    .where(AnalysisRun.session_id == item.session_id)
                    .order_by(AnalysisRun.created_at.desc())
                    .limit(1)
                )
                result.append(
                    AnalysisSessionView(
                        session_id=item.session_id,
                        title=item.title,
                        status=cast(Literal["active", "archived"], item.status),
                        last_run_status=last_run.status if last_run else None,
                        created_at=item.created_at,
                        updated_at=item.updated_at,
                    )
                )
            return result

    @staticmethod
    def _events_for(session: Session, run: AnalysisRun) -> list[dict]:
        rows = list(
            session.scalars(
                select(AnalysisRunEvent)
                .where(
                    AnalysisRunEvent.run_id == run.run_id,
                    AnalysisRunEvent.event_type != "run.finished",
                )
                .order_by(AnalysisRunEvent.seq)
            )
        )
        # 迁移前历史没有 event 表记录，保留原 JSON 投影兼容读取。
        source = [row.payload for row in rows] if rows else list(run.events or [])
        return [_visible_event(payload) for payload in source]

    def get_session(self, context: TrustedContext, session_id: UUID) -> AnalysisSessionDetail:
        tenant_id, workspace_id, owner_id = _scope(context)
        with self._session() as session:
            analysis = session.scalar(
                select(AnalysisSession).where(
                    AnalysisSession.session_id == session_id,
                    AnalysisSession.tenant_id == tenant_id,
                    AnalysisSession.workspace_id == workspace_id,
                    AnalysisSession.owner_user_id == owner_id,
                )
            )
            if analysis is None:
                raise DurableRunError("not_found", "未找到该分析会话。")
            messages = list(
                session.scalars(
                    select(AnalysisMessage)
                    .where(AnalysisMessage.session_id == session_id)
                    .order_by(AnalysisMessage.sequence)
                )
            )
            runs = list(
                session.scalars(
                    select(AnalysisRun)
                    .where(AnalysisRun.session_id == session_id)
                    .order_by(AnalysisRun.created_at)
                )
            )
            last_run = runs[-1] if runs else None
            return AnalysisSessionDetail(
                session=AnalysisSessionView(
                    session_id=analysis.session_id,
                    title=analysis.title,
                    status=cast(Literal["active", "archived"], analysis.status),
                    last_run_status=last_run.status if last_run else None,
                    created_at=analysis.created_at,
                    updated_at=analysis.updated_at,
                ),
                messages=[
                    AnalysisMessageView(
                        message_id=item.message_id,
                        role=cast(Literal["user", "assistant"], item.role),
                        content=item.content,
                        sequence=item.sequence,
                        created_at=item.created_at,
                    )
                    for item in messages
                ],
                runs=[
                    AnalysisRunView(
                        run_id=item.run_id,
                        request_id=item.request_id,
                        question=item.question,
                        status=item.status,
                        result=item.result,
                        events=self._events_for(session, item),
                        created_at=item.created_at,
                        updated_at=item.updated_at,
                    )
                    for item in runs
                ],
            )

    def decide(
        self, context: TrustedContext, run_id: UUID, decision: str, *, wait_id: UUID | None = None
    ) -> RunDecisionView:
        tenant_id, workspace_id, owner_id = _scope(context)
        with self._session() as session:
            # 与领取、终态提交及取消使用相同加锁顺序。
            owned = session.execute(self._owned_run(context, run_id)).one_or_none()
            if owned is None:
                raise DurableRunError("not_found", "未找到该运行。")
            _, candidate = owned
            job = None
            if candidate is not None:
                if candidate.dispatchable:
                    lock_tenant(session, tenant_id)
                job = session.scalar(
                    select(AnalysisJob)
                    .where(AnalysisJob.job_id == candidate.job_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            run = session.scalar(
                select(AnalysisRun)
                .join(AnalysisSession, AnalysisSession.session_id == AnalysisRun.session_id)
                .where(
                    AnalysisRun.run_id == run_id,
                    AnalysisSession.tenant_id == tenant_id,
                    AnalysisSession.workspace_id == workspace_id,
                    AnalysisSession.owner_user_id == owner_id,
                )
                .with_for_update(of=AnalysisRun)
                .execution_options(populate_existing=True)
            )
            if run is None:
                raise DurableRunError("not_found", "未找到该运行。")
            wait = session.scalar(select(AnalysisWait).where(AnalysisWait.run_id == run_id))
            if wait is None:
                raise DurableRunError("not_found", "该运行没有待审批提案。")
            now = datetime.now(UTC)
            # 将决定绑定到用户实际看到的等待记录，防止过期页面批准后续动作。
            if wait_id is not None and wait.wait_id != wait_id:
                raise DurableRunError("conflict", "审批对象已变化，请重新加载。")
            comparable = now if wait.expires_at.tzinfo is not None else now.replace(tzinfo=None)
            if wait.status == "pending" and wait.expires_at < comparable:
                wait.status = "expired"
                wait.decided_at = now
                session.commit()
            if wait.status == "expired":
                raise DurableRunError("expired", "该确认已过期。")
            target = "approved" if decision == "approve" else "rejected"
            resume_after = None
            if job is not None and job.dispatchable:
                # 审批等待是上一段的最后一帧，续流从该事件之后开始。
                resume_after = session.scalar(
                    select(func.max(AnalysisRunEvent.seq)).where(
                        AnalysisRunEvent.run_id == run_id,
                        AnalysisRunEvent.event_type == "run.finished",
                    )
                )
            if wait.status in {"approved", "rejected"}:
                if wait.status == target:
                    return RunDecisionView(
                        run_id=run_id,
                        wait_id=wait.wait_id,
                        status=cast(Literal["approved", "rejected", "expired"], wait.status),
                        message="该决定已记录。",
                        resume_after=resume_after if run.status == "running" else None,
                    )
                raise DurableRunError("conflict", "该确认已有不同决定。")
            if run.status != "waiting":
                raise DurableRunError("conflict", "本次运行已离开审批等待状态。")
            if job is not None and job.dispatchable:
                self._check_queue_capacity(session, tenant_id)
            wait.status = target
            wait.decision = target
            wait.decided_at = now
            if job is not None and job.dispatchable:
                # 决定与复用原 Job 原子提交，重复回调不产生第二条任务。
                job.status = "ready"
                job.available_at = now
                job.updated_at = now
                run.status = "running"
                run.result = None
                run.updated_at = now
                session.commit()
                return RunDecisionView(
                    run_id=run_id,
                    wait_id=wait.wait_id,
                    status=target,
                    message="决定已记录，分析已重新排队。",
                    resume_after=resume_after,
                )
            analysis = session.get(AnalysisSession, run.session_id)
            answer = (
                "已批准该动作。课堂不写入实际预算，分析已收口。"
                if decision == "approve"
                else "已拒绝该动作，分析已收口。"
            )
            run.status = "completed"
            run.result = {
                "status": "completed",
                "final_answer": answer,
                "file": {"status": "none"},
            }
            run.updated_at = now
            if job is not None:
                job.status = "done"
                job.worker_id = None
                job.boot_id = None
                job.lease_token = None
                job.lease_expires_at = None
                job.updated_at = now
            if analysis is not None:
                analysis.updated_at = now
            last = session.scalar(
                select(AnalysisMessage.sequence)
                .where(AnalysisMessage.session_id == run.session_id)
                .order_by(AnalysisMessage.sequence.desc())
                .limit(1)
            )
            session.add(
                AnalysisMessage(
                    message_id=uuid4(),
                    session_id=run.session_id,
                    role="assistant",
                    content=answer,
                    sequence=(last or 0) + 1,
                    meta={"run_id": str(run_id), "decision": decision},
                    created_at=now,
                )
            )
            session.commit()
            label = "已批准" if decision == "approve" else "已拒绝"
            return RunDecisionView(
                run_id=run_id,
                wait_id=wait.wait_id,
                status=cast(Literal["approved", "rejected", "expired"], wait.status),
                message=f"{label}，分析已收口；课堂不执行实际副作用。",
            )


__all__ = ["DurableRunError", "DurableRuns"]
