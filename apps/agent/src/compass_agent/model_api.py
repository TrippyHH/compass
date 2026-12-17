"""Private Agent API. Only the BFF may supply a trusted, already-authorized context."""

import asyncio
import base64
import hmac
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from compass_agent.database import get_engine
from compass_agent.llm.catalog import catalog_page
from compass_agent.llm.policy import LogicalPolicy
from compass_agent.models.errors import ModelError, message
from compass_agent.models.lifecycle import root_task
from compass_agent.models.repository import ModelRepository
from compass_agent.models.secrets import SecretStore
from compass_agent.models.service import ModelService
from compass_agent.routing.service import RoutingService
from compass_agent.schemas import (
    AvailableModels,
    CallRecordView,
    CallResponse,
    CatalogPage,
    ChatCallInput,
    FinalEvent,
    ModelChangePage,
    ModelErrorDetail,
    ModelErrorResponse,
    ProviderCreate,
    ProviderPage,
    ProviderPatch,
    ProviderView,
    RoutedCallResponse,
    RoutingFinalEvent,
    RoutingStartEvent,
    SavedProvider,
    ShowcaseCatalog,
    ShowcaseFinal,
    ShowcaseInput,
    ShowcaseReport,
    ShowcaseStart,
    StartEvent,
    TestCallInput,
    TrustedContext,
)
from compass_agent.settings import get_settings

router = APIRouter(
    prefix="/v1/models",
    tags=["models"],
    responses={
        422: {"model": ModelErrorResponse},
        401: {"model": ModelErrorResponse},
        403: {"model": ModelErrorResponse},
        404: {"model": ModelErrorResponse},
        409: {"model": ModelErrorResponse},
        503: {"model": ModelErrorResponse},
    },
)


def get_model_service(request: Request):
    settings = get_settings()
    return ModelService(
        ModelRepository(
            get_engine(),
            SecretStore(settings.compass_model_encryption_key),
            settings.compass_model_allowed_origins,
        ),
        gate=request.app.state.execution_gate,
    )


def trusted_context(
    authorization: Annotated[str | None, Header()] = None,
    x_compass_context: Annotated[str | None, Header()] = None,
) -> TrustedContext:
    token = get_settings().compass_agent_service_token
    if not token:
        raise ModelError("unavailable", 503)
    if not authorization or not hmac.compare_digest(
        authorization.encode(), ("Bearer " + token).encode()
    ):
        raise ModelError("unauthenticated", 401)
    try:
        if not x_compass_context or len(x_compass_context) > 4096:
            raise ValueError()
        decoded = base64.urlsafe_b64decode(x_compass_context + "=" * (-len(x_compass_context) % 4))
        return TrustedContext.model_validate_json(decoded)
    except (ValueError, ValidationError) as exc:
        raise ModelError("forbidden", 403) from exc


Context = Annotated[TrustedContext, Depends(trusted_context)]
Service = Annotated[ModelService, Depends(get_model_service)]


def require(context, purpose, scope):
    if context.purpose not in purpose or context.scope.kind != scope:
        raise ModelError("forbidden", 403)


def page_size(value):
    if value not in {20, 50, 100}:
        raise ModelError("validation_failed")
    return value


@router.get("/catalog", response_model=CatalogPage)
def catalog(
    context: Context,
    q: str = Query(default="", max_length=100),
    vendor: str | None = Query(default=None, max_length=200),
    page: int = Query(default=1, ge=1),
    page_size_: int = Query(default=20, alias="page_size"),
):
    require(context, {"manage"}, "platform")
    return catalog_page(q, vendor, page, page_size(page_size_))


@router.get("/providers", response_model=ProviderPage)
def providers(
    context: Context,
    service: Service,
    q: str = Query(default="", max_length=100),
    kind: Literal["llm", "decision"] | None = None,
    page: int = Query(default=1, ge=1),
    page_size_: int = Query(default=20, alias="page_size"),
):
    require(context, {"manage"}, "platform")
    return service.repository.list(q, kind, page, page_size(page_size_))


@router.post("/providers", response_model=SavedProvider, status_code=201)
def create_provider(body: ProviderCreate, context: Context, service: Service):
    require(context, {"manage"}, "platform")
    return service.repository.save(body, context)


@router.get("/providers/{provider_id}", response_model=ProviderView)
def provider(provider_id: UUID, context: Context, service: Service):
    require(context, {"manage"}, "platform")
    return service.repository.get(provider_id)


@router.patch("/providers/{provider_id}", response_model=SavedProvider)
def patch_provider(provider_id: UUID, body: ProviderPatch, context: Context, service: Service):
    require(context, {"manage"}, "platform")
    return service.repository.save(body, context, provider_id)


@router.get("/providers/{provider_id}/changes", response_model=ModelChangePage)
def changes(
    provider_id: UUID,
    context: Context,
    service: Service,
    page: int = Query(default=1, ge=1),
    page_size_: int = Query(default=20, alias="page_size"),
):
    require(context, {"manage"}, "platform")
    return service.repository.changes(provider_id, page, page_size(page_size_))


@router.get("/operations/{operation_id}", response_model=SavedProvider)
def operation(operation_id: UUID, context: Context, service: Service):
    require(context, {"manage"}, "platform")
    return service.repository.operation(operation_id)


@router.get("/available", response_model=AvailableModels)
def available(context: Context, service: Service, view: Literal["chat", "module"] = "chat"):
    require(context, {"chat" if view == "chat" else "module_read"}, "tenant")
    return service.repository.available()


async def invoke(request, service, context, call_id, provider_id, value):
    spec = await service.prepare(call_id, provider_id, value, context)
    if not value.stream:
        return await root_task(
            request,
            service.run(
                spec,
                value,
                disconnect=request.is_disconnected,
                logical_policy=LogicalPolicy(max_attempts=1),
            ),
        )

    async def events():
        queue = asyncio.Queue(maxsize=16)

        async def emit(event):
            await queue.put(event)

        runner = root_task(
            request,
            service.run(spec, value, emit=emit, logical_policy=LogicalPolicy(max_attempts=1)),
        )
        pending = None
        try:
            start = StartEvent(
                call_id=call_id, provider_id=provider_id, config_version=spec.spec.config_version
            )
            yield encode_event(start)
            while True:
                pending = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait({runner, pending}, return_when=asyncio.FIRST_COMPLETED)
                if pending in done:
                    yield encode_event(pending.result())
                    pending = None
                    continue
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
                pending = None
                while not queue.empty():
                    yield encode_event(queue.get_nowait())
                result = runner.result()
                final = FinalEvent.model_validate(
                    result.model_dump(
                        exclude={"kind", "text", "tool_calls", "answers", "raw_response"}
                    )
                )
                yield encode_event(final)
                break
        finally:
            if pending:
                pending.cancel()
            if not runner.done():
                runner.cancel()
            try:
                await asyncio.shield(runner)
            except (Exception, asyncio.CancelledError):
                pass

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "private, no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/reliability/scenarios", response_model=ShowcaseCatalog)
def reliability_scenarios(context: Context):
    require(context, {"manage"}, "platform")
    from compass_agent.reliability.service import CATALOG

    return CATALOG


@router.post("/reliability/runs", response_model=ShowcaseReport)
async def reliability_run(body: ShowcaseInput, request: Request, context: Context):
    require(context, {"manage"}, "platform")
    if request.app.state.showcase_running:
        raise ModelError("runtime_overloaded", 503)

    async def events():
        # Acquire admission when iteration starts; check/increment contains no await.
        if request.app.state.showcase_running:
            raise ModelError("runtime_overloaded", 503)
        request.app.state.showcase_running = True
        queue = asyncio.Queue(maxsize=32)
        from compass_agent.reliability.service import run_showcase

        async def emit(event):
            await queue.put(event)

        runner = root_task(request, run_showcase(body, context, emit))
        pending = None
        try:
            yield encode_event(ShowcaseStart(call_id=body.call_id))
            while True:
                pending = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait({runner, pending}, return_when=asyncio.FIRST_COMPLETED)
                if pending in done:
                    yield encode_event(pending.result())
                    pending = None
                    continue
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
                pending = None
                while not queue.empty():
                    yield encode_event(queue.get_nowait())
                yield encode_event(ShowcaseFinal(**runner.result().model_dump()))
                break
        finally:
            if pending:
                pending.cancel()
            runner.cancel()
            await asyncio.gather(runner, *([pending] if pending else []), return_exceptions=True)
            request.app.state.showcase_running = False

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "private, no-store", "X-Accel-Buffering": "no"},
    )


def encode_event(event):
    encoded = event.model_dump_json()
    if len(encoded.encode()) > 2 * 1048576:
        raise ModelError("response_too_large", 503)
    return "event: " + event.type + "\ndata: " + encoded + "\n\n"


@router.post(
    "/providers/{provider_id}/tests",
    response_model=CallResponse,
    responses={
        200: {
            "content": {
                "text/event-stream": {
                    "schema": {"type": "string", "description": "SSE ModelEvent records"}
                }
            }
        }
    },
)
async def test_model(
    provider_id: UUID, body: TestCallInput, request: Request, context: Context, service: Service
):
    require(context, {"test"}, "platform")
    return await invoke(request, service, context, body.call_id, provider_id, body.input)


@router.post(
    "/calls",
    response_model=RoutedCallResponse,
    responses={
        200: {
            "content": {
                "text/event-stream": {
                    "schema": {"type": "string", "description": "SSE ModelEvent records"}
                }
            }
        }
    },
)
async def chat(body: ChatCallInput, request: Request, context: Context, service: Service):
    require(context, {"chat"}, "tenant")
    routing = RoutingService(service)
    if not body.input.stream:
        task = root_task(request, routing.run(body, context))

        async def watch():
            while not await request.is_disconnected():
                await asyncio.sleep(0.05)

        watcher = asyncio.create_task(watch())
        try:
            done, _ = await asyncio.wait({task, watcher}, return_when=asyncio.FIRST_COMPLETED)
            if watcher in done:
                task.cancel()
                raise asyncio.CancelledError()
            return await task
        finally:
            watcher.cancel()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, watcher, return_exceptions=True)

    async def events():
        queue = asyncio.Queue(maxsize=16)

        async def emit(event):
            await queue.put(event)

        runner = root_task(request, routing.run(body, context, emit))
        pending = None
        try:
            yield encode_event(RoutingStartEvent(call_id=body.call_id))
            while True:
                pending = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait({runner, pending}, return_when=asyncio.FIRST_COMPLETED)
                if pending in done:
                    yield encode_event(pending.result())
                    pending = None
                    continue
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
                pending = None
                while not queue.empty():
                    yield encode_event(queue.get_nowait())
                result = runner.result()
                yield encode_event(RoutingFinalEvent(**result.model_dump()))
                break
        finally:
            if pending:
                pending.cancel()
            if not runner.done():
                runner.cancel()
            await asyncio.gather(runner, *([pending] if pending else []), return_exceptions=True)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "private, no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/calls/{call_id}", response_model=CallRecordView)
def get_call(call_id: UUID, context: Context, service: Service):
    require(context, {"chat"}, "tenant")
    return service.repository.call(call_id, context)


@router.get("/test-calls/{call_id}", response_model=CallRecordView)
def get_test_call(call_id: UUID, context: Context, service: Service):
    require(context, {"test"}, "platform")
    return service.repository.call(call_id, context)


def error_response(error):
    return JSONResponse(
        status_code=error.status,
        content=ModelErrorResponse(
            error=ModelErrorDetail(
                code=error.code,
                message=message(error.code),
                requestId=str(uuid4()),
                currentVersion=error.current_version,
            )
        ).model_dump(exclude_none=True),
        headers={"Cache-Control": "private, no-store"},
    )


class ModelBoundaryMiddleware:
    """Bound request bodies before FastAPI parsing and sanitize all model API failures."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope.get("path", "").startswith("/v1/models"):
            return await self.app(scope, receive, send)
        limit = (
            2 * 1048576
            if scope["method"] == "POST"
            and (scope["path"].endswith("/tests") or scope["path"].endswith("/calls"))
            else 65536
        )
        body = bytearray()
        while True:
            msg = await receive()
            if msg["type"] == "http.disconnect":
                return
            body.extend(msg.get("body", b""))
            if len(body) > limit:
                return await error_response(ModelError("validation_failed"))(scope, receive, send)
            if not msg.get("more_body", False):
                break
        delivered = False

        async def bounded_receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        async def no_store(message):
            if message["type"] == "http.response.start":
                headers = [
                    (k, v) for k, v in message.get("headers", []) if k.lower() != b"cache-control"
                ]
                message["headers"] = [*headers, (b"cache-control", b"private, no-store")]
            await send(message)

        try:
            await self.app(scope, bounded_receive, no_store)
        except SQLAlchemyError:
            await error_response(ModelError("unavailable", 503))(scope, bounded_receive, no_store)
