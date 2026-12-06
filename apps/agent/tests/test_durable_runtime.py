from uuid import uuid4

import pytest
from compass_agent.models.entities import Base
from compass_agent.runtime.store import DurableRunError, DurableRuns
from compass_agent.schemas import (
    AnalysisFileNone,
    RunApprovalView,
    RunCompleted,
    RunWaiting,
    TenantScope,
    TrustedContext,
)
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool


def context() -> TrustedContext:
    return TrustedContext(
        actor_user_id=uuid4(),
        scope=TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4()),
        purpose="chat",
    )


@pytest.fixture
def store():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    try:
        yield DurableRuns(engine)
    finally:
        engine.dispose()


def test_start_and_finish_completed_run(store) -> None:
    ctx = context()
    run_id = uuid4()
    session_id = store.start(
        ctx, run_id=run_id, request_id=uuid4(), question="本周 GMV 为什么下降？"
    )
    sessions = store.list_sessions(ctx)
    assert [item.session_id for item in sessions] == [session_id]
    assert sessions[0].last_run_status == "running"

    result = RunCompleted(final_answer="因为渠道 A 下滑。", file=AnalysisFileNone())
    store.finish(run_id, result, [])
    detail = store.get_session(ctx, session_id)
    assert detail.session.last_run_status == "completed"
    assert [message.role for message in detail.messages] == ["user", "assistant"]
    assert detail.messages[-1].content == "因为渠道 A 下滑。"
    assert detail.runs[0].result["status"] == "completed"


def test_wait_decision_is_idempotent_and_conflicts(store) -> None:
    ctx = context()
    run_id = uuid4()
    store.start(ctx, run_id=run_id, request_id=uuid4(), question="调整预算")
    approval = RunApprovalView(
        approval_id=uuid4(),
        tool_name="apply_budget",
        effect="external_write",
        arguments_preview="{}",
    )
    wait_id = uuid4()
    store.finish(
        run_id,
        RunWaiting(run_id=run_id, wait_id=wait_id, approval=approval),
        [],
    )
    approved = store.decide(ctx, run_id, "approve")
    assert approved.status == "approved"
    assert "已批准" in approved.message
    assert store.decide(ctx, run_id, "approve").status == "approved"
    with pytest.raises(DurableRunError) as conflict:
        store.decide(ctx, run_id, "reject")
    assert conflict.value.code == "conflict"


def test_other_owner_cannot_read_session(store) -> None:
    ctx = context()
    session_id = store.start(ctx, run_id=uuid4(), request_id=uuid4(), question="private")
    other = TrustedContext(
        actor_user_id=uuid4(),
        scope=TenantScope(
            kind="tenant",
            tenant_id=ctx.scope.tenant_id,  # type: ignore[union-attr]
            workspace_id=ctx.scope.workspace_id,  # type: ignore[union-attr]
        ),
        purpose="chat",
    )
    with pytest.raises(DurableRunError) as missing:
        store.get_session(other, session_id)
    assert missing.value.code == "not_found"
