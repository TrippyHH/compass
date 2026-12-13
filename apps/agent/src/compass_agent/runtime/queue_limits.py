"""用权威 Job 状态计算每个租户的队列与执行容量。"""

from hashlib import sha256
from uuid import UUID

from compass_agent.models.entities import AnalysisJob
from compass_agent.settings import TenantRunLimits
from sqlalchemy import func, select
from sqlalchemy.orm import Session

LEASED = ("leased", "reclaiming")
DEFAULT_LIMITS = TenantRunLimits()


def lock_tenant(session: Session, tenant_id: UUID, *, wait: bool = True) -> bool:
    """受理和领取使用同一事务锁。领取遇到忙租户时继续扫描其他租户。"""
    if session.get_bind().dialect.name != "postgresql":
        # SQLite 用于单线程单测，生产并发由 PostgreSQL 裁决。
        return True
    key = int.from_bytes(
        sha256(b"compass:analysis-queue:" + tenant_id.bytes).digest()[:8],
        "big",
        signed=True,
    )
    if wait:
        session.execute(select(func.pg_advisory_xact_lock(key)))
        return True
    return session.scalar(select(func.pg_try_advisory_xact_lock(key))) is True


def count_jobs(session: Session, tenant_id: UUID, statuses: tuple[str, ...]) -> int:
    return (
        session.scalar(
            select(func.count())
            .select_from(AnalysisJob)
            .where(
                AnalysisJob.tenant_id == tenant_id,
                AnalysisJob.dispatchable.is_(True),
                AnalysisJob.status.in_(statuses),
            )
        )
        or 0
    )
