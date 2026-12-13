"""专供受信任 Worker 使用的队列与执行权接口。"""

from __future__ import annotations

import asyncio
import hmac
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import ValidationError

from compass_agent.model_api import ModelAPIError, _begin_root, _finish_root, _wait_disconnect
from compass_agent.runtime.control import OwnerKey, RunControl
from compass_agent.runtime.executor import (
    AgentExecutor,
    CheckpointWriteError,
    ExecutorCheckpoint,
    RunCommand,
)
from compass_agent.runtime.scheduler import JobGrant, JobScheduler
from compass_agent.schemas import (
    AnalysisRunStart,
    RunCanceled,
    RunCleanupUnconfirmed,
    RunFailed,
    RunPacketEvent,
    TenantScope,
    TrustedContext,
    WorkerActionResponse,
    WorkerAdvanceRequest,
    WorkerAdvanceResponse,
    WorkerClaimRequest,
    WorkerClaimResponse,
    WorkerFinishRequest,
    WorkerHeartbeatResponse,
    WorkerLeaseCredentials,
    WorkerLeaseGrant,
)
from compass_agent.settings import get_settings

router = APIRouter(prefix="/v1/internal/worker", tags=["internal-worker"])


def _authorize(request: Request) -> None:
    """Worker 凭据单独配置，避免复用面向 Web BFF 的服务身份。"""
    settings = get_settings()
    if not settings.compass_worker_api_enabled:
        raise ModelAPIError("unavailable", message="Worker 执行器尚未启用。")
    expected = settings.compass_worker_service_token
    if not expected:
        raise ModelAPIError("unavailable", message="Worker 服务身份未配置。")
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if (
        scheme.lower() != "bearer"
        or not token
        or not hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))
    ):
        raise ModelAPIError("unauthenticated")


def _scheduler(request: Request) -> JobScheduler:
    scheduler = getattr(request.app.state, "job_scheduler", None)
    if scheduler is None:
        raise ModelAPIError("unavailable", message="Worker 调度器尚未就绪。")
    return scheduler


def _grant_view(grant: JobGrant) -> WorkerLeaseGrant:
    return WorkerLeaseGrant(
        job_id=grant.job_id,
        run_id=grant.run_id,
        tenant_id=grant.tenant_id,
        worker_id=grant.worker_id,
        boot_id=grant.boot_id,
        lease_token=grant.token,
        epoch=grant.epoch,
        attempt_id=grant.attempt_id,
        attempt_no=grant.attempt_no,
        lease_expires_at=grant.expires_at,
        request_id=grant.request_id,
        question=grant.question,
        input_payload=grant.input_payload,
        trusted_context=grant.trusted_context,
        checkpoint=grant.checkpoint,
        checkpoint_version=grant.checkpoint_version,
    )


def _current_grant(
    request: Request,
    job_id: UUID,
    worker_id: str,
    boot_id: str,
    token: str,
    epoch: int,
) -> JobGrant:
    grant = _scheduler(request).lookup_grant(
        job_id,
        worker_id=worker_id,
        boot_id=boot_id,
        token=token,
        epoch=epoch,
    )
    if grant is None:
        raise ModelAPIError("conflict", message="Worker 执行权或检查点版本已变化。")
    return grant


@router.post("/jobs/claim", response_model=WorkerClaimResponse, include_in_schema=False)
def claim_job(request: Request, payload: WorkerClaimRequest) -> WorkerClaimResponse:
    _authorize(request)
    grant = _scheduler(request).claim(payload.worker_id, payload.boot_id)
    return WorkerClaimResponse(grant=_grant_view(grant) if grant else None)


@router.post(
    "/jobs/{job_id}/heartbeat", response_model=WorkerHeartbeatResponse, include_in_schema=False
)
def heartbeat_job(
    request: Request, job_id: UUID, payload: WorkerLeaseCredentials
) -> WorkerHeartbeatResponse:
    _authorize(request)
    grant = _current_grant(
        request,
        job_id,
        payload.worker_id,
        payload.boot_id,
        payload.lease_token,
        payload.epoch,
    )
    renewed = _scheduler(request).heartbeat(grant)
    if renewed is None:
        raise ModelAPIError("conflict", message="Worker 执行权已失效。")
    return WorkerHeartbeatResponse(lease_expires_at=renewed.expires_at)


@router.post(
    "/jobs/{job_id}/advance", response_model=WorkerAdvanceResponse, include_in_schema=False
)
def advance_job(
    request: Request, job_id: UUID, payload: WorkerAdvanceRequest
) -> WorkerAdvanceResponse:
    _authorize(request)
    grant = _current_grant(
        request,
        job_id,
        payload.worker_id,
        payload.boot_id,
        payload.lease_token,
        payload.epoch,
    )
    advanced = _scheduler(request).advance(
        grant,
        payload.event,
        payload.checkpoint,
        expected_version=payload.expected_checkpoint_version,
    )
    if advanced is None:
        raise ModelAPIError("conflict", message="Worker 执行权已失效。")
    seq, version = advanced
    return WorkerAdvanceResponse(seq=seq, checkpoint_version=version)


@router.post("/jobs/{job_id}/finish", response_model=WorkerActionResponse, include_in_schema=False)
def finish_job(
    request: Request, job_id: UUID, payload: WorkerFinishRequest
) -> WorkerActionResponse:
    _authorize(request)
    grant = _current_grant(
        request,
        job_id,
        payload.worker_id,
        payload.boot_id,
        payload.lease_token,
        payload.epoch,
    )
    accepted = _scheduler(request).finish_result(grant, payload.result)
    if not accepted:
        raise ModelAPIError("conflict", message="Worker 执行权已失效。")
    return WorkerActionResponse(accepted=True)


@router.post("/jobs/{job_id}/execute", response_model=WorkerActionResponse, include_in_schema=False)
async def execute_job(
    request: Request, job_id: UUID, payload: WorkerLeaseCredentials
) -> WorkerActionResponse:
    """在 Agent 内运行模型和工具，Worker 负责持有、维持续租并触发执行。"""
    _authorize(request)
    scheduler = _scheduler(request)
    grant = await asyncio.to_thread(
        _current_grant,
        request,
        job_id,
        payload.worker_id,
        payload.boot_id,
        payload.lease_token,
        payload.epoch,
    )
    active = getattr(request.app.state, "worker_active_attempts", None)
    if active is None:
        active = request.app.state.worker_active_attempts = set()
    status = await asyncio.to_thread(scheduler.execution_status, grant)
    if status is None or grant.attempt_id in active:
        raise ModelAPIError("conflict", message="Worker 执行权已变化或本次 Attempt 正在推进。")
    if status == "cancelling":
        result = (
            RunCleanupUnconfirmed(message="原执行者已失联，无法确认在途操作已清理。")
            if await asyncio.to_thread(scheduler.took_over_lost_attempt, grant)
            else RunCanceled(reason="user")
        )
        if not await asyncio.to_thread(scheduler.finish_result, grant, result):
            raise ModelAPIError("conflict")
        return WorkerActionResponse(accepted=True)
    approved = await asyncio.to_thread(scheduler.approval_outcome, grant)
    if approved is not None:
        if not await asyncio.to_thread(scheduler.finish_result, grant, approved):
            raise ModelAPIError("conflict")
        return WorkerActionResponse(accepted=True)
    executor: AgentExecutor | None = getattr(request.app.state, "agent_executor", None)
    if executor is None:
        raise ModelAPIError("unavailable", message="分析执行器尚未就绪。")
    context = TrustedContext.model_validate(grant.trusted_context)
    scope = context.scope
    if not isinstance(scope, TenantScope):
        raise ModelAPIError("forbidden")
    try:
        source = {
            key: value for key, value in grant.input_payload.items() if not key.startswith("_")
        }
        command_data = AnalysisRunStart.model_validate(
            {**source, "request_id": grant.request_id, "question": grant.question}
        )
        checkpoint = (
            ExecutorCheckpoint.model_validate(grant.checkpoint)
            if grant.checkpoint is not None
            else None
        )
    except ValidationError:
        if not await asyncio.to_thread(
            scheduler.finish_result, grant, RunFailed(error_code="invalid_checkpoint")
        ):
            raise ModelAPIError("conflict") from None
        return WorkerActionResponse(accepted=True)
    timeout = command_data.constraints.timeout_seconds
    if timeout is not None:
        created_at = grant.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)
        timeout = timeout - int((datetime.now(UTC) - created_at).total_seconds())
    if timeout is not None and timeout <= 0:
        if not await asyncio.to_thread(
            scheduler.finish_result, grant, RunFailed(error_code="run_timeout")
        ):
            raise ModelAPIError("conflict")
        return WorkerActionResponse(accepted=True)

    disconnected = asyncio.Event()

    async def check_dispatch() -> None:
        try:
            current = await asyncio.to_thread(scheduler.execution_status, grant)
        except Exception:
            # 读取失败时禁止继续派发，保留已提交的 Checkpoint 等待接管。
            current = None
        if current == "cancelling":
            control.request_stop("user")
        elif current != "running" or disconnected.is_set():
            disconnected.set()
            control.request_stop("shutdown")

    control = RunControl(
        owner=OwnerKey(
            actor_user_id=context.actor_user_id,
            tenant_id=scope.tenant_id,
            workspace_id=scope.workspace_id,
        ),
        run_id=grant.run_id,
        deadline_seconds=timeout,
        before_dispatch=check_dispatch,
    )
    history = grant.input_payload.get("_execution_history")
    command = RunCommand(
        request_id=grant.request_id,
        question=grant.question,
        history=(
            tuple((item[0], item[1]) for item in history)
            if history is not None
            else tuple((item.question, item.answer) for item in command_data.history)
        ),
        selection=command_data.selection,
        constraints=command_data.constraints,
        showcase=command_data.showcase,
    )
    pending: list[RunPacketEvent] = []
    version = grant.checkpoint_version
    try:
        observation = _begin_root(
            request, call_id=grant.attempt_id, context=context, purpose="chat", streamed=False
        )
    except Exception:
        observation = None
    trace_id = observation.trace_id if observation is not None else None

    async def emit(event: RunPacketEvent) -> None:
        pending.append(event)

    async def save(snapshot: ExecutorCheckpoint) -> None:
        nonlocal version
        if disconnected.is_set():
            raise ModelAPIError("conflict")
        advanced = await asyncio.to_thread(
            scheduler.advance_batch,
            grant,
            pending.copy(),
            snapshot.model_dump(mode="json"),
            expected_version=version,
            trace_id=trace_id,
        )
        if advanced is None:
            raise ModelAPIError("conflict")
        _, version = advanced
        pending.clear()

    async def monitor() -> None:
        while not disconnected.is_set():
            await check_dispatch()
            if control.stop_reason is not None:
                return
            try:
                await asyncio.wait_for(disconnected.wait(), timeout=0.5)
            except TimeoutError:
                pass
        control.request_stop("shutdown")

    if grant.attempt_id in active:
        _finish_root(observation, "incomplete")
        raise ModelAPIError("conflict", message="本次 Worker Attempt 正在推进。")
    active.add(grant.attempt_id)
    watcher = asyncio.create_task(_wait_disconnect(request, disconnected))
    lease = asyncio.create_task(monitor())
    outcome = "incomplete"
    try:
        result = await executor.run(
            command,
            context,
            control,
            emit,
            observation,
            checkpoint=checkpoint,
            save_checkpoint=save,
        )
        if disconnected.is_set():
            raise ModelAPIError("conflict")
        if not await asyncio.to_thread(
            scheduler.finish_result, grant, result, events=pending, trace_id=trace_id
        ):
            raise ModelAPIError("conflict")
        outcome = result.status
    except CheckpointWriteError as exc:
        raise ModelAPIError("unavailable", message="执行进度未能提交，等待接管。") from exc
    finally:
        _finish_root(observation, outcome)
        active.discard(grant.attempt_id)
        watcher.cancel()
        lease.cancel()
        await asyncio.gather(watcher, lease, return_exceptions=True)
    return WorkerActionResponse(accepted=True)
