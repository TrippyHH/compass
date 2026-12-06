"""Agent Run API：一次任务一条 SSE 进度流，终止走独立 POST。

启动请求只负责鉴权、注册 Run 和启动生产任务；SSE 生成器只消费事件队列与
终态。取消接口只回执，Run 主任务负责清理并写唯一终态。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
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
)
from compass_agent.runtime.control import (
    OwnerKey,
    RunCapacityExceeded,
    RunControl,
    RunRegistry,
)
from compass_agent.runtime.executor import AgentExecutor, RunCommand, message_for
from compass_agent.schemas import (
    AnalysisCancelAccepted,
    AnalysisCancelAck,
    AnalysisCancelAlreadyTerminal,
    AnalysisRunStart,
    RunFailed,
    RunFinished,
    RunPacket,
    RunStarted,
    TenantScope,
    TrustedContext,
)

router = APIRouter(prefix="/v1/analysis", tags=["analysis"])

# 事件数由执行器上限约束（≤6 轮、每轮少量工具事件），64 足够且保持有界。
QUEUE_EVENTS = 64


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
) -> None:
    """Run 生产任务：执行、收口唯一终态、登记摘要并投递结束哨兵。"""

    async def emit(event: Any) -> None:
        _put(queue, event)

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
        # 无论正常、失败还是关闭，都必须写终态并把 Run 从活动表移除，
        # 否则取消接口和容量槽会看到不一致状态。
        if result is None:
            result = control.terminal or control.abandon(
                "internal_error", message_for("internal_error")
            )
        registry.finish(control)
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
            event=RunStarted(),
        )
        while True:
            item = await queue.get()
            if item is None:
                break
            sequence += 1
            yield _packet(request_id=request_id, run_id=run_id, seq=sequence, event=item)
        # 队列哨兵表示生产任务已结束；再取生产任务的返回值作为唯一终态。
        result = await runner
        if result is None:
            result = control.terminal
        if result is not None:
            yield final_event(result)
    finally:
        stop.set()
        watcher.cancel()
        if not runner.done():
            # 先记录停止、再做可能被取消的 await：即使生成器被断流取消，
            # 生产任务仍会继续有界清理，并把终态留给取消接口查询。
            control.request_stop("disconnect")
        await asyncio.gather(watcher, return_exceptions=True)


@router.post("/runs")
async def start_run(
    request: Request,
    payload: AnalysisRunStart,
    context: TrustedContext = Depends(tenant_chat),
) -> StreamingResponse:
    """创建 Run 并立即返回 SSE；注册表满时在开流前返回 429。"""

    _check_body(request)
    _guard_roots(request)
    registry = _registry(request)
    try:
        control = registry.register(_owner(context))
    except RunCapacityExceeded as exc:
        raise ModelAPIError("too_many_runs", message="当前分析任务较多，请稍后重试。") from exc
    executor = _executor(request)
    # 观测根句柄与生产任务都可能在关闭竞态中失败；失败时释放已注册的 Run。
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
    command = RunCommand(
        request_id=payload.request_id,
        question=payload.question,
        history=tuple((item.question, item.answer) for item in payload.history),
        selection=payload.selection,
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
        ),
        media_type="text/event-stream",
        headers={
            **_headers(),
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
            "X-Compass-Run-Id": str(control.id),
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
    if summary is None or summary.owner != owner:
        raise ModelAPIError("not_found")
    return AnalysisCancelAck(
        AnalysisCancelAlreadyTerminal(run_id=run_id, terminal_status=summary.status)
    )
