"""PostgreSQL-backed job claims with epoch fencing for independent Workers."""

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from typing import cast
from uuid import UUID, uuid4

from compass_agent.models.entities import (
    AnalysisAttempt,
    AnalysisCheckpoint,
    AnalysisJob,
    AnalysisMessage,
    AnalysisRun,
    AnalysisRunEvent,
    AnalysisSession,
    AnalysisWait,
)
from compass_agent.runtime.queue_limits import DEFAULT_LIMITS, LEASED, count_jobs, lock_tenant
from compass_agent.schemas import (
    AnalysisFileNone,
    RunCanceled,
    RunCompleted,
    RunFailed,
    RunPacketEvent,
    RunResult,
    RunWaiting,
)
from compass_agent.settings import TenantRunLimits
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session


@dataclass(frozen=True, slots=True)
class JobGrant:
    job_id: UUID
    run_id: UUID
    tenant_id: UUID
    worker_id: str
    boot_id: str
    token: str
    epoch: int
    attempt_id: UUID
    attempt_no: int
    expires_at: datetime
    request_id: UUID
    question: str
    created_at: datetime
    input_payload: dict
    trusted_context: dict
    checkpoint: dict | None = None
    checkpoint_version: int = 0


class JobScheduler:
    """为 Worker 发放短期执行权；所有写入都在同一数据库事务内裁决。"""

    def __init__(
        self, engine, lease_seconds: int = 15, *, limits: dict[UUID, TenantRunLimits] | None = None
    ) -> None:
        if lease_seconds < 3 or lease_seconds > 300:
            raise ValueError("lease_seconds must be between 3 and 300")
        self.engine = engine
        self.lease_seconds = lease_seconds
        self.limits = limits or {}

    @staticmethod
    def _now(session: Session) -> datetime:
        """生产租约使用 PostgreSQL 时钟，避免不同 Agent 节点的时钟偏差。"""
        if session.get_bind().dialect.name == "postgresql":
            value = session.scalar(select(func.clock_timestamp()))
            if isinstance(value, datetime):
                return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
            raise RuntimeError("PostgreSQL did not return its current timestamp")
        return datetime.now(UTC)

    def _candidate(self, session: Session, now: datetime) -> AnalysisJob | None:
        ready = and_(AnalysisJob.status == "ready", AnalysisJob.available_at <= now)
        expired = and_(AnalysisJob.status.in_(LEASED), AnalysisJob.lease_expires_at <= now)
        occupied = (
            select(AnalysisJob.tenant_id, func.count().label("total"))
            .where(AnalysisJob.dispatchable.is_(True), AnalysisJob.status.in_(LEASED))
            .group_by(AnalysisJob.tenant_id)
            .subquery()
        )
        tenants = session.execute(
            select(AnalysisJob.tenant_id, func.coalesce(occupied.c.total, 0))
            .outerjoin(occupied, occupied.c.tenant_id == AnalysisJob.tenant_id)
            .where(AnalysisJob.dispatchable.is_(True), or_(ready, expired))
            .group_by(AnalysisJob.tenant_id, occupied.c.total)
            .order_by(
                func.coalesce(occupied.c.total, 0),
                func.min(AnalysisJob.available_at),
                AnalysisJob.tenant_id,
            )
        ).all()
        for tenant_id, _ in tenants:
            if not lock_tenant(session, tenant_id, wait=False):
                continue
            limit = self.limits.get(tenant_id, DEFAULT_LIMITS).concurrent
            # 用锁内状态裁决。已过期的租约仍占原槽位，允许接管而不增加占用。
            allowed = (
                expired if count_jobs(session, tenant_id, LEASED) >= limit else or_(ready, expired)
            )
            job = session.scalar(
                select(AnalysisJob)
                .where(
                    AnalysisJob.tenant_id == tenant_id,
                    AnalysisJob.dispatchable.is_(True),
                    allowed,
                )
                .order_by(AnalysisJob.available_at, AnalysisJob.created_at, AnalysisJob.job_id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if job is not None:
                return job
        return None

    def claim(self, worker_id: str, boot_id: str) -> JobGrant | None:
        """优先从占用较少的租户领取，租户内部按可用时间调度。"""
        with Session(self.engine) as session, session.begin():
            job = self._candidate(session, self._now(session))
            if job is None:
                return None
            now = self._now(session)
            # 接管时先封存上一轮 Attempt，再在同一事务里授予新 epoch。
            if job.status in {"leased", "reclaiming"}:
                previous = session.scalar(
                    select(AnalysisAttempt)
                    .where(
                        AnalysisAttempt.run_id == job.run_id,
                        AnalysisAttempt.epoch == job.epoch,
                        AnalysisAttempt.status == "running",
                    )
                    .with_for_update()
                )
                if previous is not None:
                    previous.status = "lease_lost"
                    previous.error_code = "lease_expired"
                    previous.ended_at = now
            # 每次新领取都提升 epoch 并更换不可猜测的 token；旧 Worker 的 grant 随即失效。
            job.epoch += 1
            job.attempts += 1
            job.status = "leased"
            job.worker_id = worker_id
            job.boot_id = boot_id
            job.lease_token = token_urlsafe(32)
            job.lease_expires_at = now + timedelta(seconds=self.lease_seconds)
            job.updated_at = now
            # 刚才的赋值建立非空不变量；显式检查也防止 ORM 配置异常发出空 grant。
            token = job.lease_token
            expires_at = job.lease_expires_at
            if token is None or expires_at is None:
                raise RuntimeError("lease grant fields were not persisted in the transaction")
            latest = session.scalar(
                select(AnalysisCheckpoint)
                .where(AnalysisCheckpoint.run_id == job.run_id)
                .order_by(AnalysisCheckpoint.version.desc())
                .limit(1)
            )
            run = session.get(AnalysisRun, job.run_id)
            analysis = session.get(AnalysisSession, run.session_id) if run is not None else None
            if run is None or analysis is None:
                raise RuntimeError("analysis job has no owning Run or Session")
            attempt = AnalysisAttempt(
                attempt_id=uuid4(),
                run_id=job.run_id,
                attempt_no=job.attempts,
                worker_id=worker_id,
                boot_id=boot_id,
                epoch=job.epoch,
                status="running",
                started_at=now,
            )
            session.add(attempt)
            grant = JobGrant(
                job_id=job.job_id,
                run_id=job.run_id,
                tenant_id=job.tenant_id,
                worker_id=worker_id,
                boot_id=boot_id,
                token=token,
                epoch=job.epoch,
                attempt_id=attempt.attempt_id,
                attempt_no=attempt.attempt_no,
                expires_at=expires_at,
                request_id=run.request_id,
                question=run.question,
                created_at=run.created_at,
                input_payload=job.input_payload,
                trusted_context={
                    "actor_user_id": str(analysis.owner_user_id),
                    "scope": {
                        "kind": "tenant",
                        "tenant_id": str(analysis.tenant_id),
                        "workspace_id": str(analysis.workspace_id),
                    },
                    "purpose": "chat",
                },
                checkpoint=latest.state if latest is not None else None,
                checkpoint_version=latest.version if latest is not None else 0,
            )
        return grant

    def lookup_grant(
        self,
        job_id: UUID,
        *,
        worker_id: str,
        boot_id: str,
        token: str,
        epoch: int,
    ) -> JobGrant | None:
        """按短期凭据从数据库重建 grant，不信任请求重复提交的租户上下文。"""
        with Session(self.engine) as session:
            now = self._now(session)
            job = session.get(AnalysisJob, job_id)
            if not self._owns_fields(job, worker_id, boot_id, token, epoch, now):
                return None
            assert job is not None
            run = session.get(AnalysisRun, job.run_id)
            analysis = session.get(AnalysisSession, run.session_id) if run is not None else None
            attempt = session.scalar(
                select(AnalysisAttempt).where(
                    AnalysisAttempt.run_id == job.run_id,
                    AnalysisAttempt.epoch == job.epoch,
                    AnalysisAttempt.status == "running",
                )
            )
            latest = session.scalar(
                select(AnalysisCheckpoint)
                .where(AnalysisCheckpoint.run_id == job.run_id)
                .order_by(AnalysisCheckpoint.version.desc())
                .limit(1)
            )
            if run is None or analysis is None or attempt is None:
                return None
            assert job.lease_token is not None
            assert job.lease_expires_at is not None
            return JobGrant(
                job_id=job.job_id,
                run_id=job.run_id,
                tenant_id=job.tenant_id,
                worker_id=worker_id,
                boot_id=boot_id,
                token=job.lease_token,
                epoch=job.epoch,
                attempt_id=attempt.attempt_id,
                attempt_no=attempt.attempt_no,
                expires_at=job.lease_expires_at,
                request_id=run.request_id,
                question=run.question,
                created_at=run.created_at,
                input_payload=job.input_payload,
                trusted_context={
                    "actor_user_id": str(analysis.owner_user_id),
                    "scope": {
                        "kind": "tenant",
                        "tenant_id": str(analysis.tenant_id),
                        "workspace_id": str(analysis.workspace_id),
                    },
                    "purpose": "chat",
                },
                checkpoint=latest.state if latest is not None else None,
                checkpoint_version=latest.version if latest is not None else 0,
            )

    def heartbeat(self, grant: JobGrant) -> JobGrant | None:
        """只续当前未过期 grant，迟到心跳不能复活被接管的执行者。"""
        with Session(self.engine) as session, session.begin():
            job = session.scalar(
                select(AnalysisJob).where(AnalysisJob.job_id == grant.job_id).with_for_update()
            )
            now = self._now(session)
            if not self._owns(job, grant, now):
                return None
            assert job is not None
            job.lease_expires_at = now + timedelta(seconds=self.lease_seconds)
            job.updated_at = now
            expires_at = job.lease_expires_at
        return replace(grant, expires_at=expires_at)

    def execution_status(self, grant: JobGrant) -> str | None:
        """当前 Lease 的 Run 状态。返回空值时执行者必须停止。"""
        with Session(self.engine) as session:
            row = session.execute(
                select(AnalysisJob, AnalysisRun.status)
                .join(AnalysisRun, AnalysisRun.run_id == AnalysisJob.run_id)
                .where(AnalysisJob.job_id == grant.job_id)
            ).one_or_none()
            if row is None or not self._owns(row[0], grant, self._now(session)):
                return None
            return row[1]

    def took_over_lost_attempt(self, grant: JobGrant) -> bool:
        """审批恢复也会增加尝试次数，只有上一尝试失联才需核对遗留操作。"""
        if grant.attempt_no <= 1:
            return False
        with Session(self.engine) as session:
            previous = session.scalar(
                select(AnalysisAttempt.status).where(
                    AnalysisAttempt.run_id == grant.run_id,
                    AnalysisAttempt.epoch == grant.epoch - 1,
                )
            )
            # 历史不完整时保留保守处理。
            return previous in {None, "lease_lost"}

    def approval_outcome(self, grant: JobGrant) -> RunResult | None:
        """读取已提交的审批决定，恢复课堂预算流程的收尾阶段。"""
        with Session(self.engine) as session:
            # 审批属于原 Run；接管后只有当前租约可以取得其决定。
            job = session.scalar(
                select(AnalysisJob).where(AnalysisJob.job_id == grant.job_id).with_for_update()
            )
            if not self._owns(job, grant, self._now(session)):
                return None
            wait = session.scalar(select(AnalysisWait).where(AnalysisWait.run_id == grant.run_id))
            if wait is None or wait.status not in {"approved", "rejected"}:
                return None
            if wait.status == "rejected":
                answer = "已拒绝预算调整，分析已结束。"
            elif (
                wait.proposal is not None
                or (wait.approval or {}).get("tool_name") == "apply_budget"
            ):
                answer = "已批准预算调整提案。本次课堂演示已完成，未写入实际广告预算。"
            else:
                return RunFailed(
                    error_code="approval_adapter_unavailable",
                    message="审批已记录，当前工具没有可用的批准执行适配器。",
                )
            return RunCompleted(final_answer=answer, file=AnalysisFileNone())

    def advance(
        self, grant: JobGrant, event, state: dict, *, expected_version: int
    ) -> tuple[int, int] | None:
        return self.advance_batch(grant, [event], state, expected_version=expected_version)

    def advance_batch(
        self,
        grant: JobGrant,
        events: list[RunPacketEvent],
        state: dict,
        *,
        expected_version: int,
        trace_id: str | None = None,
    ) -> tuple[int, int] | None:
        """在一次事务内围栏校验，并原子追加事件和版本化执行快照。"""
        schema_version = state.get("schema_version")
        if type(schema_version) is not int or schema_version < 1:
            raise ValueError("checkpoint state requires a positive schema_version")
        with Session(self.engine) as session, session.begin():
            job = session.scalar(
                select(AnalysisJob).where(AnalysisJob.job_id == grant.job_id).with_for_update()
            )
            now = self._now(session)
            if not self._owns(job, grant, now):
                return None
            run = session.scalar(
                select(AnalysisRun).where(AnalysisRun.run_id == grant.run_id).with_for_update()
            )
            # 等待行锁期间租约可能已经过期。
            now = self._now(session)
            if run is None or not self._owns(job, grant, now):
                return None
            last_event = (
                session.scalar(
                    select(func.max(AnalysisRunEvent.seq)).where(
                        AnalysisRunEvent.run_id == grant.run_id
                    )
                )
                or 0
            )
            last_checkpoint = (
                session.scalar(
                    select(func.max(AnalysisCheckpoint.version)).where(
                        AnalysisCheckpoint.run_id == grant.run_id
                    )
                )
                or 0
            )
            # 期望版本让超时重试成为冲突，而不是重复追加相同事件。
            if last_checkpoint != expected_version:
                return None
            version = expected_version + 1
            seq = self._append_batch(session, grant, last_event, events, now, trace_id)
            session.add(
                AnalysisCheckpoint(
                    checkpoint_id=uuid4(),
                    run_id=grant.run_id,
                    version=version,
                    schema_version=schema_version,
                    event_seq=seq,
                    state=state,
                    created_at=now,
                )
            )
        return seq, version

    @staticmethod
    def _append_batch(
        session: Session,
        grant: JobGrant,
        after: int,
        events: list[RunPacketEvent],
        now: datetime,
        trace_id: str | None,
    ) -> int:
        for seq, event in enumerate(events, after + 1):
            session.add(
                AnalysisRunEvent(
                    event_id=uuid4(),
                    run_id=grant.run_id,
                    seq=seq,
                    event_type=event.type,
                    payload={
                        **event.model_dump(mode="json"),
                        "_attempt_id": str(grant.attempt_id),
                        "_trace_id": trace_id,
                    },
                    created_at=now,
                )
            )
        return after + len(events)

    def finish_result(
        self,
        grant: JobGrant,
        result: RunResult,
        *,
        events: list[RunPacketEvent] | None = None,
        trace_id: str | None = None,
    ) -> bool:
        """围栏保护终态、RunFinished 事件、回答历史和审批等待的原子提交。"""
        if isinstance(result, RunWaiting) and result.run_id != grant.run_id:
            return False
        result_status = getattr(result, "status", None)
        if result_status not in {
            "completed",
            "failed",
            "canceled",
            "cleanup_unconfirmed",
            "waiting",
            "handoff",
        }:
            raise ValueError("unsupported worker terminal result")
        with Session(self.engine) as session, session.begin():
            job = session.scalar(
                select(AnalysisJob).where(AnalysisJob.job_id == grant.job_id).with_for_update()
            )
            now = self._now(session)
            if not self._owns(job, grant, now):
                return False
            assert job is not None
            run = session.scalar(
                select(AnalysisRun).where(AnalysisRun.run_id == grant.run_id).with_for_update()
            )
            attempt = session.scalar(
                select(AnalysisAttempt)
                .where(AnalysisAttempt.attempt_id == grant.attempt_id)
                .with_for_update()
            )
            # 等待行锁期间租约可能已经过期。
            now = self._now(session)
            if run is None or attempt is None or not self._owns(job, grant, now):
                return False
            if run.status == "cancelling" and result_status != "cleanup_unconfirmed":
                # 取消已提交，即使执行者刚产生返回值，也不能再发布成功回答。
                result = RunCanceled(reason="user")
                result_status = result.status
            payload = result.model_dump(mode="json")
            seq = (
                session.scalar(
                    select(func.max(AnalysisRunEvent.seq)).where(
                        AnalysisRunEvent.run_id == grant.run_id
                    )
                )
                or 0
            )
            # 未形成 Checkpoint 的最后一轮事件与终态一次提交。
            seq = self._append_batch(session, grant, seq, events or [], now, trace_id) + 1
            if result_status == "completed":
                session.add(
                    AnalysisRunEvent(
                        event_id=uuid4(),
                        run_id=grant.run_id,
                        seq=seq,
                        event_type="finalAnswer.started",
                        payload={
                            "type": "finalAnswer.started",
                            "_attempt_id": str(grant.attempt_id),
                            "_trace_id": trace_id,
                        },
                        created_at=now,
                    )
                )
                seq += 1
            session.add(
                AnalysisRunEvent(
                    event_id=uuid4(),
                    run_id=grant.run_id,
                    seq=seq,
                    event_type="run.finished",
                    payload={
                        "type": "run.finished",
                        "result": payload,
                        "_attempt_id": str(grant.attempt_id),
                        "_trace_id": trace_id,
                    },
                    created_at=now,
                )
            )
            run.status = cast(
                str,
                {
                    "handoff": "paused",
                    "cleanup_unconfirmed": "failed",
                }.get(result_status, result_status),
            )
            run.result = payload
            run.updated_at = now
            job.status = {
                "completed": "done",
                "canceled": "canceled",
                # 保留未确认的占槽，清空租约到期时间后，自动领取不会再次派发。
                "cleanup_unconfirmed": "reclaiming",
            }.get(result_status, "blocked")
            job.lease_token = None
            job.lease_expires_at = None
            job.updated_at = now
            attempt.status = {
                "failed": "failed",
                "cleanup_unconfirmed": "failed",
                "canceled": "canceled",
            }.get(result_status, "completed")
            attempt.error_code = getattr(result, "error_code", None)
            attempt.ended_at = now
            analysis = session.get(AnalysisSession, run.session_id)
            if analysis is not None:
                analysis.updated_at = now
            if result_status == "completed":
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
                        content=getattr(result, "final_answer", ""),
                        sequence=(last or 0) + 1,
                        meta={"run_id": str(grant.run_id)},
                        created_at=now,
                    )
                )
            if isinstance(result, RunWaiting):
                wait_id = getattr(result, "wait_id", None)
                if wait_id is None:
                    raise ValueError("waiting result requires wait_id")
                session.add(
                    AnalysisWait(
                        wait_id=wait_id,
                        run_id=grant.run_id,
                        status="pending",
                        proposal=(
                            result.proposal.model_dump(mode="json") if result.proposal else None
                        ),
                        approval=(
                            result.approval.model_dump(mode="json") if result.approval else None
                        ),
                        message=result.message[:400],
                        expires_at=now + timedelta(minutes=30),
                        created_at=now,
                    )
                )
        return True

    @staticmethod
    def _owns(job: AnalysisJob | None, grant: JobGrant, now: datetime) -> bool:
        return JobScheduler._owns_fields(
            job, grant.worker_id, grant.boot_id, grant.token, grant.epoch, now
        )

    @staticmethod
    def _owns_fields(
        job: AnalysisJob | None,
        worker_id: str,
        boot_id: str,
        token: str,
        epoch: int,
        now: datetime,
    ) -> bool:
        expiry = job.lease_expires_at if job is not None else None
        # SQLite 测试驱动会丢弃时区标记；生产 PostgreSQL 返回带 UTC 时区的值。
        if expiry is not None and expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=UTC)
        return bool(
            job
            and job.status == "leased"
            and job.epoch == epoch
            and job.worker_id == worker_id
            and job.boot_id == boot_id
            and job.lease_token == token
            and expiry is not None
            and expiry > now
        )
