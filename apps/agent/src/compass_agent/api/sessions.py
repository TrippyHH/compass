"""Durable Session commands, Message JSON and the shared v2 Run SSE protocol."""

import asyncio
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse

from compass_agent.api.runs import Executor, RunContext
from compass_agent.models.errors import ModelError
from compass_agent.runtime.commands import context_reset, control
from compass_agent.runtime.durable_service import DurableRuntime
from compass_agent.runtime.journal import ExecutionJournal
from compass_agent.runtime.public_projection import stream_position
from compass_agent.runtime.public_visibility import redact_revoked_response, visible_response
from compass_agent.runtime.session_management import update_session
from compass_agent.runtime.store import TERMINAL
from compass_agent.schemas import (
    AgentResponse,
    ControlCommand,
    ControlReceipt,
    DecisionCommand,
    ExternalRunEvent,
    ReconcileCommand,
    SessionAccepted,
    SessionDeleted,
    SessionList,
    SessionListItem,
    SessionMutation,
    SessionRename,
    SessionSubmit,
    TrustedContext,
    WaitView,
)

router = APIRouter(prefix="/v1/analysis", tags=["sessions"])
internal_router = APIRouter(prefix="/v1/internal/analysis", tags=["runtime-events"])


def runtime(request: Request) -> DurableRuntime:
    value = request.app.state.durable_runtime
    if value is None:
        raise ModelError("runtime_unavailable", 503)
    return value


Runtime = Annotated[DurableRuntime, Depends(runtime)]


@router.post("/sessions/submit", status_code=202, response_model=SessionAccepted)
async def submit(
    command: SessionSubmit,
    context: RunContext,
    service: Runtime,
    executor: Executor,
    response: Response,
    request: Request,
):
    run_facts = await service.access.run_facts(context)
    registry_binding = await service.pin_semantic_registry(context)
    receipt = await asyncio.to_thread(
        service.store.submit,
        command,
        context,
        run_facts=run_facts,
        registry_binding=registry_binding,
    )
    run_id = UUID(receipt["runId"])
    run = await asyncio.to_thread(service.store.read_run, run_id, context)
    response.headers.update(
        await asyncio.to_thread(
            service.begin_observation, run_id, context, executor, request.headers
        )
    )
    if run.status == "created":
        service.schedule(run_id, executor, context)
    response.headers["Cache-Control"] = "no-store"
    return receipt


@router.post(
    "/sessions/retry", status_code=202, response_model=SessionAccepted, include_in_schema=False
)
async def retry_submission(request: Request, context: RunContext, service: Runtime):
    from fastapi.exceptions import RequestValidationError
    from pydantic import ValidationError

    await service.access.check(context)
    try:
        data = await request.json()
        if not isinstance(data, dict):
            raise ModelError("invalid_parameters", 422)
        receipt = await asyncio.to_thread(service.store.accepted_retry, data, context)
    except ValidationError as error:
        raise RequestValidationError(error.errors()) from None
    except ValueError:
        raise ModelError("invalid_parameters", 422) from None
    return Response(
        content=SessionAccepted.model_validate(receipt).model_dump_json(by_alias=True),
        media_type="application/json",
        status_code=202,
        headers={"Cache-Control": "no-store"},
    )


@router.get("/sessions", response_model=SessionList)
async def sessions(
    context: RunContext,
    service: Runtime,
    response: Response,
    limit: int = Query(20, ge=1, le=50),
    cursor: str | None = Query(None, max_length=500),
):
    await service.access.check(context)
    response.headers["Cache-Control"] = "no-store"
    return await asyncio.to_thread(service.reader.sessions, context, limit=limit, cursor=cursor)


@router.get("/sessions/{session_id}", response_model=SessionListItem)
async def session_metadata(
    session_id: UUID, context: RunContext, service: Runtime, response: Response
):
    await service.access.check(context)
    response.headers["Cache-Control"] = "no-store"
    return await asyncio.to_thread(service.reader.session, session_id, context)


async def _evaluate_revocations(
    service: DurableRuntime,
    context: TrustedContext,
    run_ids: list[UUID],
    *,
    purpose: str,
) -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """按当前来源权限批量复核消息与产物的读时授权；503 故障直接上抛，绝不静默放行或误判撤权。"""
    checker = getattr(service.store, "source_access", None)
    if checker is None or not run_ids:
        return frozenset(), frozenset(), frozenset()
    msg_lineage, art_lineage = await asyncio.to_thread(service.reader.read_source_lineage, run_ids)
    revoked_msgs: set[str] = set()
    revoked_arts: set[str] = set()
    revoked_runs: set[str] = set()
    # 对相同序列化来源集在本次请求内去重校验，避免重复查库
    cache: dict[str, bool] = {}

    async def _check(refs: list | None) -> bool:
        if not refs:
            return True
        import json as _json

        key = _json.dumps(refs, sort_keys=True, ensure_ascii=False)
        if key not in cache:
            cache[key] = await checker.is_authorized(context, refs, purpose=purpose)
        return cache[key]

    for mid, (rid, refs) in msg_lineage.items():
        if not await _check(refs):
            revoked_msgs.add(mid)
            revoked_runs.add(rid)
    for aid, (rid, refs) in art_lineage.items():
        if not await _check(refs):
            revoked_arts.add(aid)
            revoked_runs.add(rid)
    return frozenset(revoked_msgs), frozenset(revoked_arts), frozenset(revoked_runs)


@router.get("/sessions/{session_id}/messages", response_model=AgentResponse)
async def messages(
    session_id: UUID,
    context: RunContext,
    service: Runtime,
    response: Response,
    cursor: str | None = Query(None, max_length=500),
    runId: UUID | None = None,
) -> AgentResponse:
    await service.access.check(context)
    response.headers["Cache-Control"] = "no-store"
    visibility = await service.access.visibility(context)
    result = await asyncio.to_thread(
        service.reader.messages, session_id, context, cursor=cursor, run_id=runId
    )
    run_ids = [UUID(c.run_id) for c in result.cursors]
    revoked_msgs, revoked_arts, revoked_runs = await _evaluate_revocations(
        service, context, run_ids, purpose="history"
    )
    projected = visible_response(result, details=visibility["details"])
    redacted = redact_revoked_response(
        projected,
        revoked_message_ids=revoked_msgs,
        revoked_artifact_ids=revoked_arts,
        revoked_run_ids=revoked_runs,
    )
    assert redacted is not None
    return redacted


@router.patch("/sessions/{session_id}", response_model=SessionListItem)
async def rename_session(
    session_id: UUID,
    command: SessionRename,
    context: RunContext,
    service: Runtime,
    response: Response,
):
    await service.access.check(context)
    response.headers["Cache-Control"] = "no-store"
    return await asyncio.to_thread(update_session, service.store, session_id, command, context)


@router.delete("/sessions/{session_id}", response_model=SessionDeleted)
async def delete_session(
    session_id: UUID,
    command: SessionMutation,
    context: RunContext,
    service: Runtime,
    response: Response,
):
    await service.access.check(context)
    response.headers["Cache-Control"] = "no-store"
    return await asyncio.to_thread(update_session, service.store, session_id, command, context)


@router.get("/runs/{run_id}/events", response_class=StreamingResponse)
async def events(run_id: UUID, context: RunContext, service: Runtime, after: str = "0-0"):
    visibility = await service.access.visibility(context)
    run = await asyncio.to_thread(service.store.read_run, run_id, context)
    try:
        await service.streams.validate(run, after)
    except ModelError as error:
        if error.code == "stream_data_lost":
            await asyncio.to_thread(service.store.blocked, run_id, error.code)
        raise
    # 建连前先按当前来源权限复核一次（503 直接返回错误，不开启空 SSE）
    init_revoked = await _evaluate_revocations(service, context, [run_id], purpose="sse")

    async def stream():
        cursor, started, checked, sent = after, asyncio.get_running_loop().time(), 0, 0
        heartbeat_at = started
        revoked_msgs, revoked_arts, revoked_runs = init_revoked
        last_lineage_seq = run.projected_seq
        while asyncio.get_running_loop().time() - started < 60 and sent < 4 * 1024 * 1024:
            clock = asyncio.get_running_loop().time()
            if clock - checked >= 5:
                try:
                    current = await service.access.visibility(context)
                    revoked_msgs, revoked_arts, revoked_runs = await _evaluate_revocations(
                        service, context, [run_id], purpose="sse"
                    )
                except ModelError:
                    return
                if current != visibility:
                    return
                checked = clock
            current_run = await asyncio.to_thread(service.store.read_run, run_id, context)
            if current_run.projected_seq != last_lineage_seq:
                try:
                    revoked_msgs, revoked_arts, revoked_runs = await _evaluate_revocations(
                        service, context, [run_id], purpose="sse"
                    )
                except ModelError:
                    return
                last_lineage_seq = current_run.projected_seq
            await service.streams.validate(current_run, cursor)
            rows = await service.streams.rows(run_id, cursor, limit=16)
            visible = []
            for seq, entry in rows:
                if stream_position(seq) > stream_position(
                    service.streams.confirmed.get(run_id, "0-0")
                ):
                    break
                if entry.get("outboxId") and stream_position(seq) > stream_position(
                    current_run.projected_seq
                ):
                    break
                visible.append({**entry["packet"], "seq": seq})
            if visible:
                batch_end_seq = visible[-1]["seq"]
                response = AgentResponse.model_validate(
                    {
                        "protocol": "compass.run",
                        "version": 2,
                        "sessionId": str(current_run.session_id),
                        "mode": "delta",
                        "packets": visible,
                        "cursors": [{"runId": str(run_id), "seq": batch_end_seq}],
                        "page": None,
                    }
                )
                response = visible_response(response, details=visibility["details"])
                response = redact_revoked_response(
                    response,
                    revoked_message_ids=revoked_msgs,
                    revoked_artifact_ids=revoked_arts,
                    revoked_run_ids=revoked_runs,
                )
                if response is None or not response.packets:
                    # 若整批增量均因来源撤权被过滤，仅推进游标不发出空 delta 帧
                    cursor = batch_end_seq
                else:
                    body = response.model_dump_json(by_alias=True)
                    while len(body.encode()) > 256 * 1024 and len(response.packets) > 1:
                        trimmed = response.packets[:-1]
                        response = response.model_copy(
                            update={
                                "packets": trimmed,
                                "cursors": [
                                    response.cursors[0].model_copy(update={"seq": trimmed[-1].seq})
                                ],
                            }
                        )
                        body = response.model_dump_json(by_alias=True)
                    if len(body.encode()) > 256 * 1024:
                        raise ModelError("response_too_large", 503)
                    cursor = response.cursors[0].seq
                    frame = f"id: {run_id}:{cursor}\nevent: agent\ndata: {body}\n\n".encode()
                    sent += len(frame)
                    yield frame
            if (
                current_run.public_view["run"]["status"] in TERMINAL
                and cursor == current_run.projected_seq
                and not await asyncio.to_thread(service.store.pending, run_id)
            ):
                return
            if not visible:
                if clock >= heartbeat_at:
                    yield b": keepalive\n\n"
                    heartbeat_at = clock + 5
                # Read available packets promptly without waiting to fill the 16-item limit.
                await asyncio.sleep(0.05)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.post("/sessions/{session_id}/context-reset", response_model=ControlReceipt)
async def reset(
    session_id: UUID,
    command: ControlCommand,
    context: RunContext,
    service: Runtime,
    response: Response,
):
    await service.access.check(context)
    response.headers["Cache-Control"] = "no-store"
    return await asyncio.to_thread(context_reset, service.store, session_id, command, context)


async def apply_control(run_id, kind, command, context, service, executor=None):
    await service.access.check(context)
    if kind == "resume":
        run = await asyncio.to_thread(service.store.read_run, run_id, context)
        journal = ExecutionJournal(service.store, service.publisher, run_id, run.execution_epoch)
        await asyncio.to_thread(journal.validate_checkpoint)
        await service.streams.validate(run)
    receipt = await asyncio.to_thread(control, service.store, run_id, kind, command, context)
    if kind == "cancel" and run_id in service.controls:
        service.controls[run_id].request_stop("user")
    if kind == "resume" and executor is not None:
        service.schedule(run_id, executor, context)
    return receipt


@router.post("/runs/{run_id}/pause", response_model=ControlReceipt)
async def pause(
    run_id: UUID, command: ControlCommand, context: RunContext, service: Runtime, response: Response
):
    response.headers["Cache-Control"] = "no-store"
    return await apply_control(run_id, "pause", command, context, service)


@router.post("/runs/{run_id}/resume", response_model=ControlReceipt)
async def resume(
    run_id: UUID,
    command: ControlCommand,
    context: RunContext,
    service: Runtime,
    executor: Executor,
    response: Response,
):
    response.headers["Cache-Control"] = "no-store"
    return await apply_control(run_id, "resume", command, context, service, executor)


@router.post("/runs/{run_id}/decisions", response_model=ControlReceipt)
async def decide(
    run_id: UUID,
    command: DecisionCommand,
    context: RunContext,
    service: Runtime,
    executor: Executor,
    response: Response,
):
    wait_kind = await service.wait_access(
        context, run_id, command.wait_id, approval=command.decision == "approve"
    )
    # 仅对第 22 课语义等待执行前置 CAS/过期预检与 Web 语义写入，不影响管理员审批他人普通 HITL 等待
    semantic_decision = None
    decisions = getattr(service, "semantic_decisions", None)
    if wait_kind == "semantic" and decisions is not None:
        cached_receipt, session_id, wait_action_id, private_snap = await asyncio.to_thread(
            service.hitl.preflight_semantic_decision, run_id, command, context
        )
        if cached_receipt is not None:
            if cached_receipt.get("code") == "approval_expired":
                response.status_code = 409
            response.headers["Cache-Control"] = "no-store"
            return cached_receipt
        if isinstance(private_snap, dict) and private_snap.get("semanticKind"):
            semantic_payload = private_snap.get("semanticPayload") or private_snap
            semantic_decision = await decisions.apply_wait_decision(
                principal=context,
                session_id=session_id,
                run_id=run_id,
                action_id=wait_action_id,
                wait_payload=semantic_payload,
                decision=command.decision,
                choice_id=command.choice_id,
                custom_definition=command.custom_definition,
                draft_fields=command.draft_fields,
                selected_offer_id=(
                    str(command.selected_offer_id) if command.selected_offer_id else None
                ),
            )
    receipt = await asyncio.to_thread(
        service.hitl.decide,
        run_id,
        command,
        context,
        may_approve=command.decision == "approve",
        boot_id=service.boot_id,
        semantic_decision=semantic_decision,
    )
    if receipt.get("code") == "approval_expired":
        response.status_code = 409
    elif command.decision == "approve":
        service.schedule(run_id, executor, context)
    response.headers["Cache-Control"] = "no-store"
    return receipt


@router.get("/runs/{run_id}/waits/{wait_id}", response_model=WaitView)
async def wait(
    run_id: UUID, wait_id: UUID, context: RunContext, service: Runtime, response: Response
):
    await service.access.check(context)
    may_approve = False
    try:
        await service.wait_access(context, run_id, wait_id, approval=True)
        may_approve = True
    except ModelError as error:
        if error.status != 403:
            raise
    response.headers["Cache-Control"] = "no-store"
    view = await asyncio.to_thread(
        service.hitl.get, run_id, wait_id, context, may_approve=may_approve
    )
    # 展示语义等待卡时实时刷新候选项或原指标差异，确保已撤权选项不再投影（TECH_DESIGN §4.2-4.3）
    decisions = getattr(service, "semantic_decisions", None)
    if view.status == "pending" and view.semantic_kind and decisions is not None:
        payload = dict(view.semantic_payload or {})
        if view.semantic_kind == "choice":
            live_choices = await decisions.refresh_choice_options(
                principal=context, wait_payload=payload
            )
            payload["choices"] = live_choices
            view = view.model_copy(update={"semantic_payload": payload})
        elif view.semantic_kind == "semantic_revision" and payload.get("assetId"):
            preview = await service.semantic_client.revision_preview(
                context,
                str(payload["assetId"]),
                dict(payload.get("proposedFields") or {}),
            )
            payload["expectedContentHash"] = preview.get(
                "contentHash", payload.get("expectedContentHash")
            )
            payload["diffs"] = preview.get("diffs", payload.get("diffs"))
            view = view.model_copy(update={"semantic_payload": payload})
    return view


@router.post("/runs/{run_id}/reconcile", response_model=ControlReceipt)
async def reconcile(
    run_id: UUID,
    command: ReconcileCommand,
    context: RunContext,
    service: Runtime,
    executor: Executor,
    response: Response,
):
    await service.access.check(context)
    receipt = await asyncio.to_thread(service.hitl.reconcile, run_id, command, context)
    if receipt["code"] == "effect_confirmed":
        service.schedule(run_id, executor, context)
    response.headers["Cache-Control"] = "no-store"
    return receipt


@internal_router.post("/runs/{run_id}/events", response_model=ControlReceipt)
async def external_event(run_id: UUID, event: ExternalRunEvent, request: Request, service: Runtime):
    import hmac

    from compass_agent.api.models import get_model_service
    from compass_agent.api.runs import get_agent_executor

    secret = service.settings.compass_runtime_event_token.get_secret_value()
    if not secret or not hmac.compare_digest(
        request.headers.get("authorization", "").encode(), ("Bearer " + secret).encode()
    ):
        raise ModelError("unauthenticated", 401)
    receipt = await asyncio.to_thread(
        service.hitl.external_event, run_id, event, boot_id=service.boot_id
    )
    run = await asyncio.to_thread(service.store.read_run, run_id)
    context = TrustedContext.model_validate(run.config_snapshot["context"])
    executor = get_agent_executor(request, context, get_model_service(request))
    service.schedule(run_id, executor, context)
    return Response(
        content=ControlReceipt.model_validate(receipt).model_dump_json(by_alias=True),
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )
