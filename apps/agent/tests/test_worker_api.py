from uuid import uuid4

import pytest
from compass_agent.main import app
from compass_agent.models.entities import AnalysisCheckpoint, AnalysisRun, AnalysisRunEvent
from compass_agent.runtime.scheduler import JobScheduler
from compass_agent.runtime.store import DurableRunError, DurableRuns
from compass_agent.schemas import (
    AnalysisConstraints,
    RunApprovalView,
    RunCanceled,
    RunStepStarted,
    RunWaiting,
    TenantScope,
    TrustedContext,
)
from compass_agent.settings import TenantRunLimits
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session


def test_worker_api_authenticates_and_fences_advances(engine, monkeypatch) -> None:
    from compass_agent import worker_api

    monkeypatch.setattr(
        worker_api,
        "get_settings",
        lambda: type(
            "Settings",
            (),
            {
                "compass_worker_service_token": "worker-secret",
                "compass_worker_api_enabled": True,
            },
        )(),
    )
    previous = getattr(app.state, "job_scheduler", None)
    scheduler = JobScheduler(engine)
    app.state.job_scheduler = scheduler
    context = TrustedContext(
        actor_user_id=uuid4(),
        scope=TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4()),
        purpose="chat",
    )
    run_id = uuid4()
    DurableRuns(engine).start(
        context,
        run_id=run_id,
        request_id=uuid4(),
        question="Worker API 恢复运行",
        input_payload={"selection": {"mode": "auto"}},
        dispatchable=True,
    )

    try:
        with TestClient(app) as client:
            denied = client.post(
                "/v1/internal/worker/jobs/claim",
                json={"worker_id": "worker-a", "boot_id": "boot-a"},
            )
            assert denied.status_code == 401

            headers = {"Authorization": "Bearer worker-secret"}
            claimed = client.post(
                "/v1/internal/worker/jobs/claim",
                headers=headers,
                json={"worker_id": "worker-a", "boot_id": "boot-a"},
            )
            assert claimed.status_code == 200
            grant = claimed.json()["grant"]
            assert grant["run_id"] == str(run_id)
            assert grant["input_payload"]["selection"]["mode"] == "auto"
            assert grant["trusted_context"]["actor_user_id"] == str(context.actor_user_id)

            identity = {
                "worker_id": grant["worker_id"],
                "boot_id": grant["boot_id"],
                "lease_token": grant["lease_token"],
                "epoch": grant["epoch"],
            }
            advance = client.post(
                f"/v1/internal/worker/jobs/{grant['job_id']}/advance",
                headers=headers,
                json={
                    **identity,
                    "expected_checkpoint_version": 0,
                    "event": RunStepStarted(step_id=uuid4(), index=1).model_dump(mode="json"),
                    "checkpoint": {"schema_version": 1, "step": 1},
                },
            )
            assert advance.status_code == 200
            assert advance.json() == {"seq": 1, "checkpoint_version": 1}
            duplicate = client.post(
                f"/v1/internal/worker/jobs/{grant['job_id']}/advance",
                headers=headers,
                json={
                    **identity,
                    "expected_checkpoint_version": 0,
                    "event": RunStepStarted(step_id=uuid4(), index=1).model_dump(mode="json"),
                    "checkpoint": {"schema_version": 1, "step": 1},
                },
            )
            assert duplicate.status_code == 409

            finished = client.post(
                f"/v1/internal/worker/jobs/{grant['job_id']}/finish",
                headers=headers,
                json={
                    **identity,
                    "result": RunCanceled(reason="user").model_dump(mode="json"),
                },
            )
            assert finished.status_code == 200
            assert finished.json() == {"accepted": True}
    finally:
        app.state.job_scheduler = previous

    with Session(engine) as session:
        run = session.get(AnalysisRun, run_id)
        events = list(
            session.scalars(select(AnalysisRunEvent).where(AnalysisRunEvent.run_id == run_id))
        )
        checkpoints = list(
            session.scalars(select(AnalysisCheckpoint).where(AnalysisCheckpoint.run_id == run_id))
        )
    assert run is not None and run.status == "canceled"
    assert [event.event_type for event in events] == ["step.started", "run.finished"]
    assert [(item.version, item.event_seq) for item in checkpoints] == [(1, 1)]


@pytest.mark.parametrize("cancel_wait", ["none", "waiting", "resumed"])
def test_recorded_approval_reschedules_same_run_and_keeps_wait_cursor(
    engine, monkeypatch, cancel_wait: str
) -> None:
    from types import SimpleNamespace

    from compass_agent import worker_api

    monkeypatch.setattr(
        worker_api,
        "get_settings",
        lambda: SimpleNamespace(
            compass_worker_api_enabled=True, compass_worker_service_token="worker-secret"
        ),
    )
    context = TrustedContext(
        actor_user_id=uuid4(),
        scope=TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4()),
        purpose="chat",
    )
    assert isinstance(context.scope, TenantScope)
    limits = {context.scope.tenant_id: TenantRunLimits(queue=1)}
    durable, scheduler = DurableRuns(engine, limits=limits), JobScheduler(engine, limits=limits)
    monkeypatch.setattr(app.state, "job_scheduler", scheduler, raising=False)
    run_id, wait_id = uuid4(), uuid4()
    session_id = durable.start(
        context,
        run_id=run_id,
        request_id=uuid4(),
        question="调整广告预算",
        dispatchable=True,
        constraints=AnalysisConstraints(),
    )
    first = scheduler.claim("worker-a", "boot-a")
    assert first is not None
    assert scheduler.finish_result(
        first,
        RunWaiting(
            run_id=run_id,
            wait_id=wait_id,
            approval=RunApprovalView(
                approval_id=wait_id, tool_name="apply_budget", effect="external_write"
            ),
        ),
    )
    assert scheduler.claim("worker-b", "boot-b") is None
    if cancel_wait == "waiting":
        assert durable.request_cancel(context, run_id)
        assert durable.get_status(context, run_id).status == "canceled"
        with pytest.raises(DurableRunError, match="conflict"):
            durable.decide(context, run_id, "approve")
        assert scheduler.claim("worker-b", "boot-b") is None
        return
    filler = uuid4()
    durable.start(
        context,
        run_id=filler,
        request_id=uuid4(),
        question="占用队列槽位",
        dispatchable=True,
    )
    with pytest.raises(DurableRunError, match="too_many_runs"):
        durable.decide(context, run_id, "approve")
    assert durable.get_status(context, run_id).status == "waiting"
    assert durable.request_cancel(context, filler)
    with pytest.raises(DurableRunError, match="conflict"):
        durable.decide(context, run_id, "approve", wait_id=uuid4())
    decision = durable.decide(context, run_id, "approve", wait_id=wait_id)
    assert decision.resume_after == 2
    assert durable.decide(context, run_id, "approve").resume_after == 2
    assert durable.get_status(context, run_id).status == "queued"
    resumed = scheduler.claim("worker-b", "boot-b")
    assert resumed is not None and resumed.job_id == first.job_id
    assert resumed.epoch > first.epoch
    assert scheduler.approval_outcome(first) is None
    assert scheduler.approval_outcome(resumed) is not None
    if cancel_wait == "resumed":
        assert durable.request_cancel(context, run_id)
    with TestClient(app) as client:
        outcome = client.post(
            f"/v1/internal/worker/jobs/{resumed.job_id}/execute",
            headers={"Authorization": "Bearer worker-secret"},
            json={
                "worker_id": resumed.worker_id,
                "boot_id": resumed.boot_id,
                "lease_token": resumed.token,
                "epoch": resumed.epoch,
            },
        )
    assert outcome.status_code == 200, outcome.text
    if cancel_wait == "resumed":
        assert durable.get_status(context, run_id).status == "canceled"
        return
    assert durable.get_status(context, run_id).status == "completed"
    assert durable.decide(context, run_id, "approve").resume_after is None
    assert scheduler.claim("worker-c", "boot-c") is None
    assert [event["type"] for _, event in durable.events_after(context, run_id, 2)] == [
        "finalAnswer.started",
        "run.finished",
    ]
    detail = durable.get_session(context, session_id)
    assert [message.role for message in detail.messages] == ["user", "assistant"]
