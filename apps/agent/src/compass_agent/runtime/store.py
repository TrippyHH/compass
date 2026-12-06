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
    AnalysisMessage,
    AnalysisRun,
    AnalysisSession,
    AnalysisWait,
)
from compass_agent.schemas import (
    AnalysisMessageView,
    AnalysisRunView,
    AnalysisSessionDetail,
    AnalysisSessionView,
    RunDecisionView,
    TenantScope,
    TrustedContext,
)
from sqlalchemy import select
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


class DurableRuns:
    def __init__(self, engine) -> None:
        self.engine = engine

    def _session(self) -> Session:
        return Session(self.engine)

    def start(
        self,
        context: TrustedContext,
        *,
        run_id: UUID,
        request_id: UUID,
        question: str,
        session_id: UUID | None = None,
    ) -> UUID:
        tenant_id, workspace_id, owner_id = _scope(context)
        with self._session() as session:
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
                # 本切片不重放已受理 Run；拒绝同一 request_id 再起一个执行。
                raise DurableRunError("request_conflict", "请求已受理，请从历史会话查看。")
            if session_id is not None:
                analysis = session.scalar(
                    select(AnalysisSession).where(
                        AnalysisSession.session_id == session_id,
                        AnalysisSession.tenant_id == tenant_id,
                        AnalysisSession.workspace_id == workspace_id,
                        AnalysisSession.owner_user_id == owner_id,
                    )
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
            try:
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
            run.status = getattr(result, "status", "failed")
            run.result = payload
            run.events = [event.model_dump(mode="json") for event in events[-MAX_EVENTS:]]
            run.updated_at = datetime.now(UTC)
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
                        events=list(item.events or []),
                        created_at=item.created_at,
                        updated_at=item.updated_at,
                    )
                    for item in runs
                ],
            )

    def decide(self, context: TrustedContext, run_id: UUID, decision: str) -> RunDecisionView:
        tenant_id, workspace_id, owner_id = _scope(context)
        with self._session() as session:
            run = session.scalar(
                select(AnalysisRun)
                .join(AnalysisSession, AnalysisSession.session_id == AnalysisRun.session_id)
                .where(
                    AnalysisRun.run_id == run_id,
                    AnalysisSession.tenant_id == tenant_id,
                    AnalysisSession.workspace_id == workspace_id,
                    AnalysisSession.owner_user_id == owner_id,
                )
            )
            if run is None:
                raise DurableRunError("not_found", "未找到该运行。")
            wait = session.scalar(select(AnalysisWait).where(AnalysisWait.run_id == run_id))
            if wait is None:
                raise DurableRunError("not_found", "该运行没有待审批提案。")
            now = datetime.now(UTC)
            comparable = now if wait.expires_at.tzinfo is not None else now.replace(tzinfo=None)
            if wait.status == "pending" and wait.expires_at < comparable:
                wait.status = "expired"
                wait.decided_at = now
                session.commit()
            if wait.status == "expired":
                raise DurableRunError("expired", "该确认已过期。")
            target = "approved" if decision == "approve" else "rejected"
            if wait.status in {"approved", "rejected"}:
                if wait.status == target:
                    return RunDecisionView(
                        run_id=run_id,
                        wait_id=wait.wait_id,
                        status=cast(Literal["approved", "rejected", "expired"], wait.status),
                        message="该决定已记录。",
                    )
                raise DurableRunError("conflict", "该确认已有不同决定。")
            wait.status = target
            wait.decision = target
            wait.decided_at = now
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
