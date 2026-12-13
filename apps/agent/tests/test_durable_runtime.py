import asyncio
from uuid import uuid4

import pytest
from compass_agent.models.entities import Base
from compass_agent.runtime.store import DurableRunError, DurableRuns
from compass_agent.schemas import (
    AnalysisFileNone,
    RunApprovalView,
    RunCompleted,
    RunHandoff,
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


def test_stream_reads_terminal_committed_after_empty_event_page(store, monkeypatch) -> None:
    from compass_agent.main import app
    from compass_agent.run_api import stream_run_events
    from starlette.requests import Request

    ctx, run_id = context(), uuid4()
    store.start(ctx, run_id=run_id, request_id=uuid4(), question="末帧竞态")
    read_events = store.events_after
    completed = RunCompleted(final_answer="已收口", file=AnalysisFileNone())
    committed = False

    def read_then_commit(*args):
        nonlocal committed
        rows = read_events(*args)
        if not rows and not committed:
            # 精确在一次空页读完之后提交终态，下一轮必须仍能交付这一帧。
            committed = True
            store.finish(run_id, completed, [])
        return rows

    monkeypatch.setattr(store, "events_after", read_then_commit)
    monkeypatch.setattr(app.state, "durable_runs", store, raising=False)
    request = Request({"type": "http", "app": app, "headers": []})

    async def replay():
        response = await stream_run_events(request, run_id, after=0, context=ctx)
        return [frame async for frame in response.body_iterator]

    frames = asyncio.run(replay())
    assert sum('"run.finished"' in str(frame) for frame in frames) == 1


def test_request_id_reuses_identical_run_and_rejects_changed_input(store) -> None:
    ctx = context()
    run_id = uuid4()
    request_id = uuid4()
    payload = {"selection": {"mode": "auto"}}
    session_id = store.start(
        ctx,
        run_id=run_id,
        request_id=request_id,
        question="同一请求重试",
        input_payload=payload,
    )

    assert store.find_request(
        ctx,
        request_id,
        question="同一请求重试",
        session_id=None,
        input_payload=payload,
    ) == (run_id, session_id)
    with pytest.raises(DurableRunError, match="request_conflict"):
        store.find_request(
            ctx,
            request_id,
            question="改过的问题",
            session_id=None,
            input_payload=payload,
        )


def test_wait_decision_is_idempotent_and_conflicts(store) -> None:
    ctx = context()
    run_id = uuid4()
    session_id = store.start(ctx, run_id=run_id, request_id=uuid4(), question="调整预算")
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
    detail = store.get_session(ctx, session_id)
    assert detail.runs[0].status == "completed"
    assert detail.messages[-1].role == "assistant"
    assert store.decide(ctx, run_id, "approve").status == "approved"
    with pytest.raises(DurableRunError) as conflict:
        store.decide(ctx, run_id, "reject")
    assert conflict.value.code == "conflict"


def test_handoff_persists_as_paused_run_status(store) -> None:
    ctx = context()
    run_id = uuid4()
    store.start(ctx, run_id=run_id, request_id=uuid4(), question="需要人工复核")

    store.finish(run_id, RunHandoff(reason="manual_review"), [])

    _, status, result = store.replay_state(ctx, run_id)
    assert status == "paused"
    assert result is not None and result["status"] == "handoff"


def test_session_continuation_appends_run_and_uses_history(store) -> None:
    ctx = context()
    first = uuid4()
    session_id = store.start(ctx, run_id=first, request_id=uuid4(), question="第一问")
    store.finish(
        first,
        RunCompleted(final_answer="第一答", file=AnalysisFileNone()),
        [],
    )
    second = uuid4()
    store.start(
        ctx,
        run_id=second,
        request_id=uuid4(),
        question="第二问",
        session_id=session_id,
    )
    assert store.history(ctx, session_id) == [("第一问", "第一答")]
    detail = store.get_session(ctx, session_id)
    assert len(detail.runs) == 2
    assert [item.content for item in detail.messages] == ["第一问", "第一答", "第二问"]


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
