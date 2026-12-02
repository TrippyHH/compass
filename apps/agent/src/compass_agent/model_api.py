"""Agent model HTTP API: service identity, trusted context, DTOs and SSE."""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from compass_agent.models.errors import ModelError
from compass_agent.models.lifecycle import RootTaskRegistry, ServiceClosing
from compass_agent.models.service import ModelService, PreparedExecution
from compass_agent.observability.handles import RequestObservation
from compass_agent.observability.runtime import (
    ObservabilityRuntime,
    config_from_settings,
)
from compass_agent.observability.summary import ObservabilityQueryError, ProviderTarget
from compass_agent.reliability.service import ReliabilityService
from compass_agent.routing.service import RoutingService
from compass_agent.schemas import (
    AvailableModels,
    CallRecordView,
    CallResponse,
    CatalogPage,
    ChatCallInput,
    FinalEvent,
    GenerateInput,
    ModelChangePage,
    ModelComparison,
    ObservabilityStatus,
    ProviderCreate,
    ProviderPage,
    ProviderPatch,
    ProviderView,
    ReliabilityCatalog,
    ReliabilityFinalEvent,
    ReliabilityRunRequest,
    ReliabilityStartEvent,
    RoutedCallResponse,
    RoutingFinalEvent,
    RoutingStartEvent,
    SavedProvider,
    StartEvent,
    TestCallInput,
    TrustedContext,
)
from compass_agent.settings import get_settings

MAX_REQUEST_BYTES = 2 * 1024 * 1024

router = APIRouter(prefix="/v1/models", tags=["models"])

_STATUS = {
    "validation_failed": 422,
    "chat_model_not_supported": 422,
    "forbidden": 403,
    "not_found": 404,
    "conflict": 409,
    "call_already_exists": 409,
    "model_unavailable": 503,
    "unavailable": 503,
    "unauthenticated": 401,
    "model_timeout": 503,
    "capability_not_supported": 422,
    "intent_unavailable": 503,
    "intent_invalid": 503,
    "route_binding_missing": 503,
    "record_write_failed": 503,
    "observability_unavailable": 503,
}

_SAFE_MESSAGES = {
    "forbidden": "仅平台管理员可管理模型接入。",
    "not_found": "未找到可访问的模型配置。",
    "conflict": "配置已被更新，请重新加载并核对修改。",
    "call_already_exists": "该调用已存在，请按调用 ID 核对结果。",
    "chat_model_not_supported": "决策模型本期仅支持管理端测试。",
    "model_unavailable": "当前模型已不可用，请重新选择。",
    "unavailable": "模型服务暂时不可用。",
    "unauthenticated": "服务身份校验失败。",
    "validation_failed": "请检查模型配置或调用参数。",
    "model_timeout": "本次调用已超时，请稍后重试。",
    "capability_not_supported": "当前模型不支持本任务要求的能力，请选择其他模型。",
    "intent_unavailable": "意图识别暂时不可用，请稍后重试。",
    "intent_invalid": "意图识别结果无效，请调整问题后重试。",
    "route_binding_missing": "当前没有满足任务要求的可用模型。",
    "record_write_failed": "调用结果可能已产生，请按调用 ID 核对。",
    "observability_unavailable": "暂时无法读取观测数据，请重试。",
}


class ModelAPIError(Exception):
    def __init__(
        self,
        code: str,
        *,
        message: str | None = None,
        current_version: int | None = None,
    ) -> None:
        self.code = code
        self.status_code = _STATUS.get(code, 503)
        self.message = message or _SAFE_MESSAGES.get(code, "请求未能完成。")
        self.current_version = current_version
        super().__init__(self.message)


def error_response(error: ModelError) -> JSONResponse:
    api = ModelAPIError(
        error.code,
        message=error.message if error.code in {"validation_failed", "conflict"} else None,
        current_version=error.current_version,
    )
    return api_error_response(api)


def api_error_response(error: ModelAPIError) -> JSONResponse:
    payload: dict[str, Any] = {
        "error": {
            "code": error.code,
            "message": error.message,
            "requestId": str(uuid4()),
        }
    }
    if error.current_version is not None:
        payload["error"]["currentVersion"] = error.current_version
    return JSONResponse(payload, status_code=error.status_code, headers=_headers())


def _headers() -> dict[str, str]:
    return {"Cache-Control": "private, no-store", "Vary": "Cookie"}


def _require_service(request: Request) -> None:
    expected = get_settings().compass_agent_service_token
    if not expected:
        raise ModelAPIError("unavailable", message="模型服务未配置服务身份。")
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if not scheme or scheme.lower() != "bearer" or not token:
        raise ModelAPIError("unauthenticated")
    if not hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8")):
        raise ModelAPIError("unauthenticated")


def _decode_context(raw: str) -> TrustedContext:
    try:
        padded = raw + "=" * (-len(raw) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        return TrustedContext.model_validate(payload)
    except Exception as exc:
        raise ModelAPIError("unauthenticated") from exc


def _context(request: Request) -> TrustedContext:
    _require_service(request)
    raw = request.headers.get("x-compass-context")
    if not raw:
        raise ModelAPIError("unauthenticated")
    return _decode_context(raw)


def _platform(request: Request, purposes: set[str]) -> TrustedContext:
    context = _context(request)
    if context.scope.kind != "platform" or context.purpose not in purposes:
        raise ModelAPIError("forbidden")
    return context


def platform_manage(request: Request) -> TrustedContext:
    return _platform(request, {"manage", "test"})


def platform_test(request: Request) -> TrustedContext:
    return _platform(request, {"test"})


def platform_manage_only(request: Request) -> TrustedContext:
    """Observation status and the fixed comparison are manage-only, not test."""

    return _platform(request, {"manage"})


def tenant_read(request: Request) -> TrustedContext:
    context = _context(request)
    if context.scope.kind != "tenant" or context.purpose not in {"module_read", "chat"}:
        raise ModelAPIError("forbidden")
    return context


def tenant_chat(request: Request) -> TrustedContext:
    context = _context(request)
    if context.scope.kind != "tenant" or context.purpose != "chat":
        raise ModelAPIError("forbidden")
    return context


def _check_body(request: Request) -> None:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > MAX_REQUEST_BYTES:
        raise ModelAPIError("validation_failed", message="请求内容过大。")


def _service(request: Request) -> ModelService:
    service = getattr(request.app.state, "model_service", None)
    if service is None:
        raise ModelAPIError("unavailable")
    return service


def _roots(request: Request) -> RootTaskRegistry | None:
    return getattr(request.app.state, "root_tasks", None)


def _guard_roots(request: Request) -> None:
    registry = _roots(request)
    if registry is not None and registry.closing:
        raise ModelAPIError("unavailable", message="模型服务正在关闭，请稍后重试。")


def _start_root(request: Request, coro: Any) -> asyncio.Task[Any]:
    registry = _roots(request)
    try:
        return registry.start(coro) if registry is not None else asyncio.create_task(coro)
    except ServiceClosing as exc:
        coro.close()
        raise ModelAPIError("unavailable", message="模型服务正在关闭，请稍后重试。") from exc


async def _await_root(request: Request, coro: Any) -> Any:
    task = _start_root(request, coro)
    try:
        return await task
    except asyncio.CancelledError:
        task.cancel()
        raise


def _reliability(request: Request) -> ReliabilityService:
    service = getattr(request.app.state, "reliability", None)
    if service is None:
        raise ModelAPIError("unavailable")
    return service


def _observability(request: Request) -> ObservabilityRuntime | None:
    return getattr(request.app.state, "observability", None)


def _runtime_or_default(request: Request) -> ObservabilityRuntime:
    runtime = _observability(request)
    if runtime is not None:
        return runtime
    return ObservabilityRuntime(config_from_settings(get_settings()))


def _begin_root(
    request: Request,
    *,
    call_id: UUID,
    context: Any,
    purpose: str,
    streamed: bool,
    simulation: bool = False,
) -> RequestObservation | None:
    """Create the request root only after the service identity and scope passed."""

    runtime = _observability(request)
    if runtime is None:
        return None
    scope = context.scope
    tenant_id = scope.tenant_id if scope.kind == "tenant" else None
    workspace_id = scope.workspace_id if scope.kind == "tenant" else None
    root = runtime.begin_request(
        call_id=call_id,
        purpose=purpose,
        streamed=streamed,
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        actor_id=context.actor_user_id,
        simulation=simulation,
        carrier=request.headers,
    )
    if root is not None:
        # The middleware copies these after the handler returns; they are also
        # available for StreamingResponse headers before the body starts.
        request.state.observation_headers = root.headers()
    return root


def _finish_root(
    root: RequestObservation | None, status: str, error_code: str | None = None
) -> None:
    if root is None:
        return
    try:
        root.finish(status=status, error_code=error_code)
    except Exception:
        return


def _abandon_prepared(
    prepared: PreparedExecution | None, status: str, error_code: str | None = None
) -> None:
    """End a logical span prepared by a handler that never reached execution."""

    if prepared is None or prepared.logical is None:
        return
    try:
        prepared.logical.finish(status=status, error_code=error_code)
    except Exception:
        return


def _sse(event: Any) -> str:
    payload = event.model_dump(mode="json", exclude_none=True)
    return "data: " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n\n"


async def _wait_disconnect(request: Request, stop: asyncio.Event) -> None:
    """Poll for a client disconnect without depending on task cancellation.

    Starlette runs is_disconnected inside an already-cancelled anyio scope, which
    can swallow an external cancellation delivered while it is awaited. The caller
    therefore signals a stop event; this coroutine exits at its next loop instead of
    leaving a poller behind.
    """

    while not stop.is_set():
        try:
            if await request.is_disconnected():
                return
        except asyncio.CancelledError:
            raise
        except Exception:
            return
        try:
            await asyncio.wait_for(stop.wait(), timeout=0.2)
        except TimeoutError:
            continue


def _final(response: CallResponse) -> FinalEvent:
    return FinalEvent(
        call_id=response.call_id,
        provider_id=response.provider_id,
        config_version=response.config_version,
        status=response.status,
        duration_ms=response.duration_ms,
        usage=response.usage,
        error_code=response.error_code,
        upstream_outcome_unknown=response.upstream_outcome_unknown,
        requested_model=response.requested_model,
        response_model=response.response_model,
        upstream_request_id=response.upstream_request_id,
        finish_reason=response.finish_reason,
        validation=response.validation,
        execution=response.execution,
        continuation_token=response.continuation_token,
    )


def _failed_final(prepared: PreparedExecution, code: str) -> FinalEvent:
    spec = prepared.prepared.spec
    return FinalEvent(
        call_id=prepared.request.context.call_id,
        provider_id=spec.provider_id,
        config_version=spec.config_version,
        status="failed",
        duration_ms=0,
        error_code=code,
        upstream_outcome_unknown=True,
        requested_model=spec.api_model,
    )


async def _stream(
    prepared: PreparedExecution,
    service: ModelService,
    request: Request,
    observation: RequestObservation | None = None,
) -> AsyncIterator[str]:
    queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=16)
    spec = prepared.prepared.spec

    async def emit(delta: Any) -> None:
        await queue.put(delta)

    async def produce() -> None:
        try:
            response = await service.execute(
                prepared, emit=emit, disconnect=lambda stop: _wait_disconnect(request, stop)
            )
            _finish_root(observation, response.status, response.error_code)
            await queue.put(_final(response))
        except asyncio.CancelledError:
            _finish_root(observation, "canceled")
            raise
        except Exception:
            _finish_root(observation, "failed", "internal_error")
            await queue.put(_failed_final(prepared, "internal_error"))
        finally:
            await queue.put(None)

    task = _start_root(request, produce())
    try:
        yield _sse(
            StartEvent(
                call_id=prepared.request.context.call_id,
                provider_id=spec.provider_id,
                config_version=spec.config_version,
            )
        )
        while True:
            item = await queue.get()
            if item is None:
                break
            yield _sse(item)
            if getattr(item, "type", "") == "final":
                break
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def _streaming_response(
    prepared: PreparedExecution,
    service: ModelService,
    request: Request,
    observation: RequestObservation | None = None,
) -> StreamingResponse:
    return StreamingResponse(
        _stream(prepared, service, request, observation),
        media_type="text/event-stream",
        headers={
            **_headers(),
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.get("/catalog", response_model=CatalogPage)
async def catalog(
    request: Request,
    context: TrustedContext = Depends(platform_manage),
    q: str = Query(default="", max_length=200),
    vendor: str | None = Query(default=None, max_length=100),
    page: int = Query(default=1, ge=1, le=10_000),
    page_size: int = Query(default=20, ge=1, le=100),
) -> CatalogPage:
    del context
    return await _service(request).catalog(q=q, vendor=vendor, page=page, page_size=page_size)


@router.get("/providers", response_model=ProviderPage)
async def providers(
    request: Request,
    context: TrustedContext = Depends(platform_manage),
    q: str = Query(default="", max_length=200),
    page: int = Query(default=1, ge=1, le=10_000),
    page_size: int = Query(default=20, ge=1, le=100),
) -> ProviderPage:
    return await _service(request).providers(context, q=q, page=page, page_size=page_size)


@router.post("/providers", response_model=SavedProvider, status_code=201)
async def create_provider(
    request: Request,
    payload: ProviderCreate,
    context: TrustedContext = Depends(platform_manage),
) -> SavedProvider:
    _check_body(request)
    return await _service(request).create_provider(payload, context)


@router.get("/providers/{provider_id}", response_model=ProviderView)
async def provider(
    request: Request,
    provider_id: UUID,
    context: TrustedContext = Depends(platform_manage),
) -> ProviderView:
    return await _service(request).provider(provider_id, context)


@router.patch("/providers/{provider_id}", response_model=SavedProvider)
async def patch_provider(
    request: Request,
    provider_id: UUID,
    payload: ProviderPatch,
    context: TrustedContext = Depends(platform_manage),
) -> SavedProvider:
    _check_body(request)
    return await _service(request).patch_provider(provider_id, payload, context)


@router.get("/operations/{operation_id}", response_model=SavedProvider)
async def operation(
    request: Request,
    operation_id: UUID,
    context: TrustedContext = Depends(platform_manage),
) -> SavedProvider:
    return await _service(request).operation(operation_id, context)


@router.get("/providers/{provider_id}/changes", response_model=ModelChangePage)
async def changes(
    request: Request,
    provider_id: UUID,
    context: TrustedContext = Depends(platform_manage),
    page: int = Query(default=1, ge=1, le=10_000),
    page_size: int = Query(default=20, ge=1, le=100),
) -> ModelChangePage:
    return await _service(request).changes(provider_id, context, page=page, page_size=page_size)


@router.get("/available", response_model=AvailableModels)
async def available(
    request: Request,
    context: TrustedContext = Depends(tenant_read),
) -> AvailableModels:
    return await _service(request).available(context)


@router.post("/providers/{provider_id}/tests", response_model=CallResponse)
async def test_provider(
    request: Request,
    provider_id: UUID,
    payload: TestCallInput,
    context: TrustedContext = Depends(platform_test),
) -> CallResponse | StreamingResponse:
    _check_body(request)
    service = _service(request)
    streamed = isinstance(payload.input, GenerateInput) and payload.input.stream
    root = _begin_root(
        request,
        call_id=payload.call_id,
        context=context,
        purpose="test",
        streamed=streamed,
    )
    prepared: PreparedExecution | None = None
    try:
        if streamed:
            _guard_roots(request)
        prepared = await service.prepare_test(
            provider_id, payload.call_id, payload.input, context, observation=root
        )
        if streamed:
            return _streaming_response(prepared, service, request, root)
        response = await _await_root(
            request,
            service.execute(prepared, disconnect=lambda stop: _wait_disconnect(request, stop)),
        )
        _finish_root(root, response.status, response.error_code)
        return response
    except asyncio.CancelledError:
        _abandon_prepared(prepared, "canceled")
        _finish_root(root, "canceled")
        raise
    except ModelAPIError as exc:
        _abandon_prepared(prepared, "failed", exc.code)
        _finish_root(root, "failed", exc.code)
        raise
    except ModelError as exc:
        _abandon_prepared(prepared, "failed", exc.code)
        _finish_root(root, "failed", exc.code)
        raise
    except Exception:
        _abandon_prepared(prepared, "failed", "internal_error")
        _finish_root(root, "failed", "internal_error")
        raise


def _routing_final(response: RoutedCallResponse) -> RoutingFinalEvent:
    return RoutingFinalEvent.model_validate({**response.model_dump(), "type": "final"})


def _routing_failed(call_id: UUID, code: str) -> RoutingFinalEvent:
    return RoutingFinalEvent(call_id=call_id, status="failed", error_code=code)


async def _routing_stream(
    payload: ChatCallInput,
    routing: RoutingService,
    context: TrustedContext,
    request: Request,
    observation: RequestObservation | None = None,
) -> AsyncIterator[str]:
    queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=16)

    async def emit(event: Any) -> None:
        await queue.put(event)

    async def produce() -> None:
        try:
            response = await routing.run(payload, context, emit=emit, observation=observation)
            _finish_root(observation, response.status, response.error_code)
            await queue.put(_routing_final(response))
        except asyncio.CancelledError:
            _finish_root(observation, "canceled")
            raise
        except Exception:
            _finish_root(observation, "failed", "internal_error")
            await queue.put(_routing_failed(payload.call_id, "internal_error"))
        finally:
            await queue.put(None)

    task = _start_root(request, produce())
    try:
        yield _sse(RoutingStartEvent(call_id=payload.call_id))
        while True:
            item = await queue.get()
            if item is None:
                break
            yield _sse(item)
            if getattr(item, "type", "") == "final":
                break
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@router.post("/calls", response_model=RoutedCallResponse)
async def chat_call(
    request: Request,
    payload: ChatCallInput,
    context: TrustedContext = Depends(tenant_chat),
) -> RoutedCallResponse | StreamingResponse:
    _check_body(request)
    routing = RoutingService(_service(request))
    root = _begin_root(
        request,
        call_id=payload.call_id,
        context=context,
        purpose="chat",
        streamed=payload.input.stream,
    )
    try:
        if payload.input.stream:
            _guard_roots(request)
            return StreamingResponse(
                _routing_stream(payload, routing, context, request, root),
                media_type="text/event-stream",
                headers={
                    **_headers(),
                    "X-Accel-Buffering": "no",
                    "Connection": "keep-alive",
                },
            )
        response = await _await_root(request, routing.run(payload, context, observation=root))
        _finish_root(root, response.status, response.error_code)
        return response
    except asyncio.CancelledError:
        _finish_root(root, "canceled")
        raise
    except ModelAPIError as exc:
        _finish_root(root, "failed", exc.code)
        raise
    except ModelError as exc:
        _finish_root(root, "failed", exc.code)
        raise
    except Exception:
        _finish_root(root, "failed", "internal_error")
        raise


async def _reliability_stream(
    payload: ReliabilityRunRequest,
    reliability: ReliabilityService,
    active: Any,
    request: Request,
    observation: RequestObservation | None = None,
) -> AsyncIterator[str]:
    queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=64)

    async def emit(event: Any) -> None:
        await queue.put(event)

    async def produce() -> None:
        try:
            report = await reliability.execute(active, emit, observation=observation)
            _finish_root(observation, report.status)
            await queue.put(ReliabilityFinalEvent(call_id=payload.call_id, report=report))
        except asyncio.CancelledError:
            _finish_root(observation, "canceled")
            raise
        except Exception:
            _finish_root(observation, "failed", "internal_error")
            await queue.put(
                ReliabilityFinalEvent(
                    call_id=payload.call_id,
                    report=reliability.failed_report(active, "演示执行失败。"),
                )
            )
        finally:
            await queue.put(None)

    task = _start_root(request, produce())
    try:
        yield _sse(ReliabilityStartEvent(call_id=payload.call_id, scenario=payload.scenario))
        while True:
            item = await queue.get()
            if item is None:
                break
            yield _sse(item)
            if getattr(item, "type", "") == "final":
                break
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@router.get("/reliability/scenarios", response_model=ReliabilityCatalog)
async def reliability_scenarios(
    request: Request,
    context: TrustedContext = Depends(platform_manage),
) -> ReliabilityCatalog:
    del context
    return _reliability(request).catalog()


@router.post("/reliability/runs")
async def reliability_run(
    request: Request,
    payload: ReliabilityRunRequest,
    context: TrustedContext = Depends(platform_manage),
) -> StreamingResponse:
    _check_body(request)
    _guard_roots(request)
    reliability = _reliability(request)
    root = _begin_root(
        request,
        call_id=payload.call_id,
        context=context,
        purpose="manage",
        streamed=True,
        simulation=True,
    )
    try:
        active = reliability.begin(payload)
    except Exception as exc:
        _finish_root(root, "failed", getattr(exc, "code", "internal_error"))
        raise
    return StreamingResponse(
        _reliability_stream(payload, reliability, active, request, root),
        media_type="text/event-stream",
        headers={
            **_headers(),
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/reliability/runs/{call_id}/cancel", status_code=204)
async def reliability_cancel(
    request: Request,
    call_id: UUID,
    context: TrustedContext = Depends(platform_manage),
) -> Response:
    del context
    if not _reliability(request).stop(call_id):
        raise ModelAPIError("not_found", message="没有正在运行的可靠性演示。")
    return Response(status_code=204, headers=_headers())


@router.get("/calls/{call_id}", response_model=CallRecordView)
async def call_record(
    request: Request,
    call_id: UUID,
    context: TrustedContext = Depends(tenant_chat),
) -> CallRecordView:
    return await _service(request).call_record(call_id, context)


@router.get("/test-calls/{call_id}", response_model=CallRecordView)
async def test_record(
    request: Request,
    call_id: UUID,
    context: TrustedContext = Depends(platform_test),
) -> CallRecordView:
    return await _service(request).test_record(call_id, context)


@router.get("/observability", response_model=ObservabilityStatus)
async def observability_status(
    request: Request,
    context: TrustedContext = Depends(platform_manage_only),
) -> ObservabilityStatus:
    """Per-instance export status; platform administrators only."""

    del context
    return _runtime_or_default(request).status()


@router.get("/observability/summary", response_model=ModelComparison)
async def observability_summary(
    request: Request,
    provider_ids: list[UUID] | None = Query(default=None),
    window: str = Query(default="24h"),
    context: TrustedContext = Depends(platform_manage_only),
) -> ModelComparison:
    """Fixed two-model comparison over 1h/24h/7d in the local environment."""

    del context
    ids = list(provider_ids or [])
    if len(ids) != 2 or ids[0] == ids[1]:
        raise ModelAPIError("validation_failed", message="请选择两个不同的已配置模型。")
    if window not in {"1h", "24h", "7d"}:
        raise ModelAPIError("validation_failed", message="仅支持最近 1 小时、24 小时或 7 天。")
    runtime = _observability(request)
    if runtime is None or not runtime.configured:
        raise ModelAPIError("observability_unavailable", message="暂时无法读取模型对比，请重试。")
    service = _service(request)
    targets: list[ProviderTarget] = []
    for provider_id in ids:
        try:
            state = await asyncio.to_thread(service.repository.provider, provider_id)
        except ModelError as exc:
            raise ModelAPIError("not_found") from exc
        targets.append(ProviderTarget(provider_id=state.id, model=state.api_model))
    try:
        return await runtime.comparison(targets, window)
    except ObservabilityQueryError as exc:
        raise ModelAPIError(
            "observability_unavailable", message="暂时无法读取模型对比，请重试。"
        ) from exc
