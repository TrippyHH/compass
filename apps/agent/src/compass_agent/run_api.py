"""Agent Run API：一次任务一条 SSE 进度流，终止与临时查数走独立请求。

启动请求只负责鉴权、注册 Run 和启动生产任务；SSE 生成器只消费事件队列与
终态。取消接口只回执，Run 主任务负责清理并写唯一终态。
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse

from compass_agent.model_api import (
    ModelAPIError,
    _begin_root,
    _check_body,
    _finish_root,
    _guard_roots,
    _headers,
    _start_root,
    _wait_disconnect,
    tenant_chat,
    tenant_manage,
)
from compass_agent.runtime import adhoc
from compass_agent.runtime.context import plan_request
from compass_agent.runtime.control import (
    OwnerKey,
    RunCapacityExceeded,
    RunControl,
    RunRegistry,
)
from compass_agent.runtime.executor import AgentExecutor, RunCommand, message_for
from compass_agent.runtime.store import DurableRunError, DurableRuns, project_user_event
from compass_agent.schemas import (
    AdhocQueryRequest,
    AdhocQueryResponse,
    AnalysisCancelAccepted,
    AnalysisCancelAck,
    AnalysisCancelAlreadyTerminal,
    AnalysisConstraints,
    AnalysisRunStart,
    AnalysisRunStatus,
    AnalysisSessionDetail,
    AnalysisSessionView,
    RetailCatalog,
    RunDecisionRequest,
    RunDecisionView,
    RunFailed,
    RunFinalAnswerStarted,
    RunFinished,
    RunPacket,
    RunStarted,
    RunTimelineView,
    RunUsageView,
    TenantScope,
    TrustedContext,
)
from compass_agent.settings import get_settings

router = APIRouter(prefix="/v1/analysis", tags=["analysis"])

# 20 轮 × 多工具的事件量可达数百；队列满时丢弃展示事件，计划/终态另有兜底。
QUEUE_EVENTS = 512
_LOG = logging.getLogger(__name__)


def _owner(context: TrustedContext) -> OwnerKey:
    """从可信上下文提取 Run 所有者；平台作用域不能发起分析 Run。"""

    scope = context.scope
    if not isinstance(scope, TenantScope):
        raise ModelAPIError("forbidden")
    return OwnerKey(
        actor_user_id=context.actor_user_id,
        tenant_id=scope.tenant_id,
        workspace_id=scope.workspace_id,
    )


def _registry(request: Request) -> RunRegistry:
    registry = getattr(request.app.state, "run_registry", None)
    if registry is None:
        raise ModelAPIError("unavailable", message="分析执行器尚未就绪。")
    return registry


def _durable(request: Request) -> DurableRuns | None:
    return getattr(request.app.state, "durable_runs", None)


def _session_id_header(session_id: UUID) -> dict[str, str]:
    return {"X-Compass-Session-Id": str(session_id)}


def _executor(request: Request) -> AgentExecutor:
    executor = getattr(request.app.state, "agent_executor", None)
    if executor is None:
        raise ModelAPIError("unavailable", message="分析执行器尚未就绪。")
    return executor


def _packet(*, request_id: UUID, run_id: UUID, seq: int, event: Any) -> str:
    """把事件编码为 `compass.run` v1 的 SSE 数据帧。"""

    return (
        "data: "
        + json.dumps(
            RunPacket(request_id=request_id, run_id=run_id, seq=seq, event=event).model_dump(
                mode="json", exclude_none=True
            ),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n\n"
    )


def _put(queue: asyncio.Queue[Any], item: Any) -> None:
    # 入队不等待：进度不能反向阻塞执行器；队列满时丢弃展示事件，终态另有通道。
    try:
        queue.put_nowait(item)
    except asyncio.QueueFull:
        return


async def _produce(
    *,
    executor: AgentExecutor,
    command: RunCommand,
    context: TrustedContext,
    control: RunControl,
    registry: RunRegistry,
    queue: asyncio.Queue[Any],
    observation: Any | None,
    durable: DurableRuns | None = None,
) -> None:
    """Run 生产任务：执行、收口唯一终态、登记摘要并投递结束哨兵。"""

    events: list[Any] = []

    async def emit(event: Any) -> None:
        if durable is not None:
            # 先持久提交再发给当前 SSE；客户端收到的事件因此可按游标续读。
            await asyncio.to_thread(durable.append_event, control.id, event)
        events.append(event)
        # 所有实时输出使用与历史投影相同的字段白名单。
        payload = project_user_event(event.model_dump(mode="json"))
        _put(queue, type(event).model_validate(payload))

    result: Any = None
    try:
        result = await executor.run(command, context, control, emit, observation=observation)
    except asyncio.CancelledError:
        control.request_stop("shutdown")
        result = control.commit(
            RunFailed(error_code="internal_error", message=message_for("internal_error"))
        )
    except Exception:
        result = control.abandon("internal_error", message_for("internal_error"))
    finally:
        if result is None:
            result = control.terminal or control.abandon(
                "internal_error", message_for("internal_error")
            )
        if getattr(result, "status", None) == "completed":
            # 最终答案阶段由结构化事件标识；自然语言旁白不影响页面分区。
            try:
                await emit(RunFinalAnswerStarted())
            except Exception:
                _LOG.exception("failed to persist final answer phase event")
        registry.finish(control)
        if durable is not None:
            try:
                durable.finish(control.id, result, events)
            except Exception:
                # 持久化失败不能改变已提交的执行终态；页面仍可从内存收到结果。
                pass
        _finish_root(observation, getattr(result, "status", "failed"))
        _put(queue, None)


async def _stream(
    *,
    request: Request,
    run_id: UUID,
    request_id: UUID,
    queue: asyncio.Queue[Any],
    runner: asyncio.Task[Any],
    control: RunControl,
    constraints: AnalysisConstraints,
    session_id: UUID | None = None,
) -> AsyncIterator[str]:
    """SSE 生成器：先发 run.started，再按序转发进度，最后发唯一终态。"""

    stop = asyncio.Event()
    watcher = asyncio.create_task(_wait_disconnect(request, stop))
    sequence = 0

    def final_event(result: Any) -> str:
        nonlocal sequence
        sequence += 1
        return _packet(
            request_id=request_id,
            run_id=run_id,
            seq=sequence,
            event=RunFinished(result=result),
        )

    try:
        # 首帧必须在分类、推理和工具派发之前；浏览器据此拿到 Run ID 才能终止。
        sequence += 1
        yield _packet(
            request_id=request_id,
            run_id=run_id,
            seq=sequence,
            event=RunStarted(
                session_id=session_id,
                plan_mode=constraints.plan,
                max_steps=constraints.max_steps,
                timeout_seconds=constraints.timeout_seconds,
            ),
        )
        while True:
            item = await queue.get()
            if item is None:
                break
            sequence += 1
            yield _packet(request_id=request_id, run_id=run_id, seq=sequence, event=item)
        result = await runner
        if result is None:
            result = control.terminal
        if result is not None:
            yield final_event(result)
    finally:
        stop.set()
        watcher.cancel()
        # 浏览器连接只是观察者；断线不能取消已持久受理的 Run。
        # 用户显式取消必须调用独立 cancel API，服务进程退出仍由 lifespan 收口。
        await asyncio.gather(watcher, return_exceptions=True)


async def _replay_existing(
    request: Request,
    durable: DurableRuns,
    context: TrustedContext,
    *,
    run_id: UUID,
    request_id: UUID,
) -> AsyncIterator[str]:
    """重试连接复用同一 Run，按已提交序号回放并跟随后续事件。"""
    disconnected = asyncio.Event()
    watcher = asyncio.create_task(_wait_disconnect(request, disconnected))
    cursor = 0
    try:
        while not disconnected.is_set():
            # 先读状态再读事件。若已结束，终态事务中的事件此时也可读取。
            actual_request_id, status, result = await asyncio.to_thread(
                durable.replay_state, context, run_id
            )
            if actual_request_id != request_id:
                return
            rows = await asyncio.to_thread(durable.events_after, context, run_id, cursor)
            for seq, event in rows:
                cursor = seq
                yield _packet(request_id=request_id, run_id=run_id, seq=seq, event=event)
                if event.get("type") == "run.finished":
                    return
            if rows:
                # 一页读满时，较新的已提交事件仍可能在下一页。
                continue
            if status in {"completed", "failed", "canceled", "paused", "waiting"}:
                # 终态事件若因历史数据不完整而缺失，以权威结果快照补出末帧。
                terminal = RunFinished.model_validate(
                    {
                        "result": result
                        or RunFailed(
                            error_code="result_unavailable",
                            message="本次运行已结束，但结果记录暂不可用。",
                        ).model_dump(mode="json")
                    }
                )
                yield _packet(
                    request_id=request_id,
                    run_id=run_id,
                    seq=cursor + 1,
                    event=terminal,
                )
                return
            try:
                await asyncio.wait_for(disconnected.wait(), timeout=0.2)
            except TimeoutError:
                pass
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


@router.post("/runs")
async def start_run(
    request: Request,
    payload: AnalysisRunStart,
    context: TrustedContext = Depends(tenant_chat),
) -> StreamingResponse:
    """创建 Run 并立即返回 SSE；注册表满时在开流前返回 429。"""

    _check_body(request)
    registry = _registry(request)
    constraints = payload.constraints
    # 用户在问题里明确要求先列计划时，与页面开关等价，事件与执行器用同一口径。
    if constraints.plan == "auto" and plan_request(payload.question):
        constraints = constraints.model_copy(update={"plan": "required"})
    durable = _durable(request)
    input_payload = {
        "selection": payload.selection.model_dump(mode="json"),
        "constraints": constraints.model_dump(mode="json"),
        "showcase": payload.showcase,
        "history": [item.model_dump(mode="json") for item in payload.history],
    }
    if durable is not None:
        try:
            existing = await asyncio.to_thread(
                durable.find_request,
                context,
                payload.request_id,
                question=payload.question,
                session_id=payload.session_id,
                input_payload=input_payload,
            )
        except DurableRunError as exc:
            raise ModelAPIError(exc.code, message=exc.message) from exc
        if existing is not None:
            existing_run_id, existing_session_id = existing
            return StreamingResponse(
                _replay_existing(
                    request,
                    durable,
                    context,
                    run_id=existing_run_id,
                    request_id=payload.request_id,
                ),
                media_type="text/event-stream",
                headers={
                    **_headers(),
                    "X-Accel-Buffering": "no",
                    "Connection": "keep-alive",
                    "X-Compass-Run-Id": str(existing_run_id),
                    **_session_id_header(existing_session_id),
                },
            )
    settings = get_settings()
    if settings.compass_worker_api_enabled:
        if durable is None or not settings.compass_worker_service_token:
            raise ModelAPIError("unavailable", message="异步分析调度尚未就绪。")
        run_id = uuid4()
        try:
            if payload.session_id is not None:
                input_payload["_execution_history"] = await asyncio.to_thread(
                    durable.history, context, payload.session_id
                )
            session_id = await asyncio.to_thread(
                durable.start,
                context,
                run_id=run_id,
                request_id=payload.request_id,
                question=payload.question,
                session_id=payload.session_id,
                input_payload=input_payload,
                constraints=constraints,
                dispatchable=True,
            )
        except DurableRunError as exc:
            if exc.code != "request_conflict":
                raise ModelAPIError(exc.code, message=exc.message) from exc
            try:
                existing = await asyncio.to_thread(
                    durable.find_request,
                    context,
                    payload.request_id,
                    question=payload.question,
                    session_id=payload.session_id,
                    input_payload={
                        key: value
                        for key, value in input_payload.items()
                        if key != "_execution_history"
                    },
                )
            except DurableRunError as conflict:
                raise ModelAPIError(conflict.code, message=conflict.message) from conflict
            if existing is None:
                raise ModelAPIError(exc.code, message=exc.message) from exc
            run_id, session_id = existing
        return StreamingResponse(
            _replay_existing(
                request, durable, context, run_id=run_id, request_id=payload.request_id
            ),
            media_type="text/event-stream",
            headers={
                **_headers(),
                "X-Accel-Buffering": "no",
                "X-Compass-Run-Id": str(run_id),
                **_session_id_header(session_id),
            },
        )
    _guard_roots(request)
    try:
        control = registry.register(
            _owner(context),
            # None 表示不限制总期限；执行器仍对单次模型/工具执行设超时。
            deadline_seconds=constraints.timeout_seconds,
        )
    except RunCapacityExceeded as exc:
        raise ModelAPIError("too_many_runs", message="当前分析任务较多，请稍后重试。") from exc
    session_id: UUID | None = None
    if durable is not None:
        try:
            session_id = durable.start(
                context,
                run_id=control.id,
                request_id=payload.request_id,
                question=payload.question,
                session_id=payload.session_id,
                input_payload=input_payload,
                constraints=constraints,
            )
        except DurableRunError as exc:
            registry.finish(control)
            if exc.code == "request_conflict":
                try:
                    existing = await asyncio.to_thread(
                        durable.find_request,
                        context,
                        payload.request_id,
                        question=payload.question,
                        session_id=payload.session_id,
                        input_payload=input_payload,
                    )
                except DurableRunError:
                    existing = None
                if existing is not None:
                    existing_run_id, existing_session_id = existing
                    return StreamingResponse(
                        _replay_existing(
                            request,
                            durable,
                            context,
                            run_id=existing_run_id,
                            request_id=payload.request_id,
                        ),
                        media_type="text/event-stream",
                        headers={
                            **_headers(),
                            "X-Accel-Buffering": "no",
                            "Connection": "keep-alive",
                            "X-Compass-Run-Id": str(existing_run_id),
                            **_session_id_header(existing_session_id),
                        },
                    )
            raise ModelAPIError(exc.code, message=exc.message) from exc
        except Exception as exc:
            # 未能持久接收时必须拒绝请求，不能返回一个进程重启后消失的 Run。
            _LOG.exception("durable session start failed")
            registry.finish(control)
            raise ModelAPIError("unavailable", message="分析任务暂时无法持久接收。") from exc
    executor = _executor(request)
    try:
        observation = _begin_root(
            request,
            call_id=payload.request_id,
            context=context,
            purpose="chat",
            streamed=True,
        )
    except BaseException:
        registry.finish(control)
        raise
    queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=QUEUE_EVENTS)
    history = [(item.question, item.answer) for item in payload.history]
    if durable is not None and payload.session_id is not None:
        try:
            history = durable.history(context, payload.session_id)
        except DurableRunError as exc:
            registry.finish(control)
            raise ModelAPIError(exc.code, message=exc.message) from exc
    command = RunCommand(
        request_id=payload.request_id,
        question=payload.question,
        history=tuple(history),
        selection=payload.selection,
        constraints=constraints,
        showcase=payload.showcase,
    )
    try:
        runner = _start_root(
            request,
            _produce(
                executor=executor,
                command=command,
                context=context,
                control=control,
                registry=registry,
                queue=queue,
                observation=observation,
                durable=durable,
            ),
        )
    except BaseException:
        control.request_stop("shutdown")
        registry.finish(control)
        _finish_root(observation, "failed", "internal_error")
        raise
    return StreamingResponse(
        _stream(
            request=request,
            run_id=control.id,
            request_id=payload.request_id,
            queue=queue,
            runner=runner,
            control=control,
            constraints=constraints,
            session_id=session_id,
        ),
        media_type="text/event-stream",
        headers={
            **_headers(),
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
            "X-Compass-Run-Id": str(control.id),
            **(_session_id_header(session_id) if session_id else {}),
        },
    )


@router.post("/runs/{run_id}/cancel", response_model=AnalysisCancelAck)
async def cancel_run(
    request: Request,
    run_id: UUID,
    response: Response,
    context: TrustedContext = Depends(tenant_chat),
) -> AnalysisCancelAck:
    """受理终止：活动 Run 返回 202，已结束返回 200，非所有者统一 404。"""

    _check_body(request)
    registry = _registry(request)
    owner = _owner(context)
    control = registry.lookup(run_id)
    if control is not None:
        if control.owner != owner:
            raise ModelAPIError("not_found")
        if control.request_stop("user"):
            response.status_code = 202
            return AnalysisCancelAck(AnalysisCancelAccepted(run_id=run_id))
        summary = registry.summary(run_id)
        if summary is None:
            raise ModelAPIError("not_found")
        return AnalysisCancelAck(
            AnalysisCancelAlreadyTerminal(run_id=run_id, terminal_status=summary.status)
        )
    summary = registry.summary(run_id)
    if summary is not None and summary.owner == owner:
        return AnalysisCancelAck(
            AnalysisCancelAlreadyTerminal(run_id=run_id, terminal_status=summary.status)
        )
    durable = _durable(request)
    if durable is None:
        raise ModelAPIError("not_found")
    try:
        if await asyncio.to_thread(durable.request_cancel, context, run_id):
            response.status_code = 202
            return AnalysisCancelAck(AnalysisCancelAccepted(run_id=run_id))
        saved = await asyncio.to_thread(durable.get_status, context, run_id)
    except DurableRunError as exc:
        raise ModelAPIError(exc.code, message=exc.message) from exc
    if saved.result is not None:
        return AnalysisCancelAck(
            AnalysisCancelAlreadyTerminal(run_id=run_id, terminal_status=saved.result.status)
        )
    raise ModelAPIError("conflict", message="当前执行者尚未确认终止。")


@router.get("/runs/{run_id}", response_model=AnalysisRunStatus)
async def get_run_status(
    request: Request,
    run_id: UUID,
    response: Response,
    context: TrustedContext = Depends(tenant_chat),
) -> AnalysisRunStatus:
    """查询所属 Run 的持久状态，允许客户端在断线后恢复状态。"""
    durable = _durable(request)
    if durable is None:
        raise ModelAPIError("unavailable", message="持久运行存储尚未就绪。")
    response.headers.update(_headers())
    try:
        return await asyncio.to_thread(durable.get_status, context, run_id)
    except DurableRunError as exc:
        raise ModelAPIError(exc.code, message=exc.message) from exc


@router.get("/usage", response_model=RunUsageView)
async def get_workspace_usage(
    request: Request,
    response: Response,
    window_hours: int = Query(default=24, ge=1, le=168),
    context: TrustedContext = Depends(tenant_manage),
) -> RunUsageView:
    durable = _durable(request)
    if durable is None:
        raise ModelAPIError("unavailable", message="持久运行存储尚未就绪。")
    response.headers.update(_headers())
    try:
        return await asyncio.to_thread(
            durable.workspace_usage,
            context,
            window_hours,
            get_settings().compass_autonomy_micros_per_1k_tokens,
        )
    except DurableRunError as exc:
        raise ModelAPIError(exc.code, message=exc.message) from exc


@router.get("/runs/{run_id}/timeline", response_model=RunTimelineView)
async def get_run_timeline(
    request: Request,
    run_id: UUID,
    response: Response,
    after: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    context: TrustedContext = Depends(tenant_manage),
) -> RunTimelineView:
    durable = _durable(request)
    if durable is None:
        raise ModelAPIError("unavailable", message="持久运行存储尚未就绪。")
    response.headers.update(_headers())
    try:
        return await asyncio.to_thread(durable.timeline, context, run_id, after, limit)
    except DurableRunError as exc:
        raise ModelAPIError(exc.code, message=exc.message) from exc


@router.get("/runs/{run_id}/events")
async def stream_run_events(
    request: Request,
    run_id: UUID,
    after: int = Query(default=0, ge=0),
    context: TrustedContext = Depends(tenant_chat),
) -> StreamingResponse:
    """从 PostgreSQL 事件日志按游标续读；连接关闭不会影响 Run 生命周期。"""
    _check_body(request)
    durable = _durable(request)
    if durable is None:
        raise ModelAPIError("unavailable", message="持久运行存储尚未就绪。")
    try:
        request_id, status = await asyncio.to_thread(durable.stream_state, context, run_id)
    except DurableRunError as exc:
        raise ModelAPIError(exc.code, message=exc.message) from exc

    async def stream() -> AsyncIterator[str]:
        cursor = after
        current_status = status
        while True:
            rows = await asyncio.to_thread(durable.events_after, context, run_id, cursor)
            for seq, event in rows:
                cursor = seq
                packet = {
                    "protocol": "compass.run",
                    "version": 1,
                    "request_id": str(request_id),
                    "run_id": str(run_id),
                    "seq": seq,
                    "event": event,
                }
                yield f"id: {seq}\ndata: {json.dumps(packet, ensure_ascii=False)}\n\n"
            # 状态先于本轮事件读取：若终态恰好在空查询后提交，下一轮仍能读到末帧。
            if current_status not in {"running", "queued", "cancelling"} and not rows:
                return
            if not rows:
                yield ": keep-alive\n\n"
                await asyncio.sleep(0.5)
            _, current_status = await asyncio.to_thread(durable.stream_state, context, run_id)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={**_headers(), "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@router.get("/retail/catalog", response_model=RetailCatalog)
async def retail_catalog(
    request: Request,
    response: Response,
    context: TrustedContext = Depends(tenant_chat),
) -> RetailCatalog:
    """列出当前 Retail 只读连接授权的表与字段。"""

    _check_body(request)
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return await _executor(request).adhoc.catalog(context)
    except adhoc.AdhocError as exc:
        raise ModelAPIError(exc.code, message=exc.message) from exc


@router.post("/retail/query", response_model=AdhocQueryResponse)
async def retail_query(
    request: Request,
    payload: AdhocQueryRequest,
    response: Response,
    context: TrustedContext = Depends(tenant_chat),
) -> AdhocQueryResponse:
    """执行一条受控只读 SELECT；写操作、多语句与越权访问被拒绝。"""

    _check_body(request)
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return await _executor(request).adhoc.query(context, payload.sql)
    except adhoc.AdhocError as exc:
        raise ModelAPIError(exc.code, message=exc.message) from exc


@router.get("/sessions", response_model=list[AnalysisSessionView])
def list_sessions(
    request: Request, context: TrustedContext = Depends(tenant_chat)
) -> list[AnalysisSessionView]:
    durable = _durable(request)
    if durable is None:
        return []
    try:
        return durable.list_sessions(context)
    except DurableRunError as exc:
        raise ModelAPIError(exc.code, message=exc.message) from exc


@router.get("/sessions/{session_id}", response_model=AnalysisSessionDetail)
def get_session(
    request: Request, session_id: UUID, context: TrustedContext = Depends(tenant_chat)
) -> AnalysisSessionDetail:
    durable = _durable(request)
    if durable is None:
        raise ModelAPIError("not_found", message="当前未启用持久会话。")
    try:
        return durable.get_session(context, session_id)
    except DurableRunError as exc:
        raise ModelAPIError(exc.code, message=exc.message) from exc


@router.post("/runs/{run_id}/decision", response_model=RunDecisionView)
def decide_run(
    request: Request,
    run_id: UUID,
    payload: RunDecisionRequest,
    context: TrustedContext = Depends(tenant_chat),
) -> RunDecisionView:
    durable = _durable(request)
    if durable is None:
        raise ModelAPIError("not_found", message="当前未启用持久审批。")
    try:
        return durable.decide(context, run_id, payload.decision, wait_id=payload.wait_id)
    except DurableRunError as exc:
        code = exc.code if exc.code in {"not_found", "conflict"} else "conflict"
        raise ModelAPIError(code, message=exc.message) from exc
