from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from compass_agent.database import DemoSale, get_engine, get_session
from compass_agent.llm import catalog
from compass_agent.llm.admission import ExecutionGate
from compass_agent.llm.litellm_chat import LiteLLMChatAdapter
from compass_agent.llm.runtime import Runtime
from compass_agent.llm.systemone_decision import SystemOneDecisionAdapter
from compass_agent.model_api import ModelAPIError, error_response
from compass_agent.model_api import router as model_router
from compass_agent.models.errors import ModelError
from compass_agent.models.lifecycle import RootTaskRegistry
from compass_agent.models.secrets import ModelContinuationCodec
from compass_agent.models.service import ModelService
from compass_agent.observability.runtime import ObservabilityRuntime, config_from_settings
from compass_agent.reliability.service import ReliabilityService
from compass_agent.routing.dictionary import catalog as routing_catalog
from compass_agent.run_api import router as run_router
from compass_agent.runtime.control import RunRegistry
from compass_agent.runtime.executor import build_executor
from compass_agent.runtime.retail import RetailService, load_retail_config
from compass_agent.runtime.scheduler import JobScheduler
from compass_agent.runtime.store import DurableRuns
from compass_agent.schemas import DemoOverview, Health
from compass_agent.settings import get_settings
from compass_agent.worker_api import router as worker_router
from compass_agent.workflow_api import router as workflow_router
from compass_agent.workflows.assets import WorkflowAssets
from compass_agent.workflows.drafts import WorkflowDrafts
from compass_agent.workflows.service import HybridWorkflows


def build_model_service(
    gate: ExecutionGate | None = None,
    observability: ObservabilityRuntime | None = None,
) -> ModelService:
    # Build the read-only catalogs once at startup so no call pays the import cost
    # and an invalid routing dictionary fails deployment instead of a request.
    catalog.records()
    routing_catalog()
    codec = ModelContinuationCodec()
    runtime = Runtime(
        {
            "litellm_chat": LiteLLMChatAdapter(codec),
            "systemone_decision": SystemOneDecisionAdapter(),
        }
    )
    return ModelService(get_engine(), runtime, gate=gate, observability=observability)


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    runtime = getattr(application.state, "observability", None)
    if runtime is None:
        runtime = ObservabilityRuntime(config_from_settings(settings))
    application.state.observability = runtime
    service = getattr(application.state, "model_service", None)
    if service is None:
        service = build_model_service(observability=runtime)
        application.state.model_service = service
    else:
        service.attach_observability(runtime)
    # Production builds exactly one ModelService, so its gate is the process gate.
    # Tests may inject a service; the lifespan then exposes the injected gate.
    application.state.execution_gate = getattr(service, "gate", None) or ExecutionGate(
        settings.compass_execution_capacity,
        settings.compass_execution_inflight,
    )
    application.state.root_tasks = RootTaskRegistry()
    if getattr(application.state, "durable_runs", None) is None:
        application.state.durable_runs = DurableRuns(
            get_engine(), limits=settings.compass_tenant_run_limits
        )
    if getattr(application.state, "job_scheduler", None) is None:
        application.state.job_scheduler = JobScheduler(
            get_engine(), limits=settings.compass_tenant_run_limits
        )
    application.state.reliability = ReliabilityService()
    # Retail 配置失败只禁用工具；随后装配 Run 执行器与活动 Run 注册表。
    application.state.retail = RetailService(load_retail_config(settings))
    if getattr(application.state, "workflow_assets", None) is None:
        application.state.workflow_assets = WorkflowAssets(get_engine())
    if getattr(application.state, "workflow_drafts", None) is None:
        application.state.workflow_drafts = WorkflowDrafts()
    workflows = getattr(application.state, "workflows", None)
    if workflows is None:
        workflows = HybridWorkflows(
            assets=application.state.workflow_assets,
            drafts=application.state.workflow_drafts,
            retail_service=application.state.retail,
        )
        application.state.workflows = workflows
    executor = getattr(application.state, "agent_executor", None)
    if executor is None:
        executor = build_executor(service, application.state.retail, workflows=workflows)
        application.state.agent_executor = executor
    # 测试可能注入注册表；上一个 lifespan 已关闭的注册表不能复用。
    run_registry = getattr(application.state, "run_registry", None)
    if run_registry is None or run_registry.closed:
        run_registry = RunRegistry()
        application.state.run_registry = run_registry
    try:
        yield
    finally:
        reliability = getattr(application.state, "reliability", None)
        if reliability is not None:
            await reliability.shutdown()
        # 先让活动 Run 停止并在有界窗口内清理，再关闭根任务与观测。
        registry = getattr(application.state, "run_registry", None)
        if registry is not None:
            await registry.close()
        root_tasks = getattr(application.state, "root_tasks", None)
        if root_tasks is not None:
            await root_tasks.close()
        # Model roots settle first; observation shutdown then gets its own bounded
        # budget and may drop queued spans instead of holding the process open.
        await runtime.shutdown()


app = FastAPI(
    title="Compass Agent",
    version="0.1.0",
    description="Commerce analysis scaffold",
    lifespan=lifespan,
)
app.state.model_service = build_model_service()
app.include_router(model_router)
app.include_router(run_router)
app.include_router(workflow_router)
app.include_router(worker_router)


@app.middleware("http")
async def observation_response_headers(request: Request, call_next):
    response = await call_next(request)
    headers = getattr(request.state, "observation_headers", None)
    if headers:
        for key, value in headers.items():
            response.headers[key] = value
    return response


@app.middleware("http")
async def model_cache_headers(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/v1/models"):
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Vary"] = "Cookie"
    return response


@app.exception_handler(ModelError)
async def model_error_handler(_: Request, exc: ModelError) -> JSONResponse:
    return error_response(exc)


@app.exception_handler(ModelAPIError)
async def model_api_error_handler(_: Request, exc: ModelAPIError) -> JSONResponse:
    from compass_agent.model_api import api_error_response

    return api_error_response(exc)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        {
            "error": {
                "code": "validation_failed",
                "message": "请检查输入字段、范围和版本。",
                "requestId": str(uuid4()),
            }
        },
        status_code=422,
        headers={"Cache-Control": "private, no-store"},
    )


@app.get("/healthz", response_model=Health, operation_id="health")
def health() -> Health:
    return Health()


@app.get("/readyz", response_model=Health, operation_id="readiness")
def readiness() -> Health:
    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1 FROM demo_daily_sales LIMIT 1"))
            connection.execute(text("SELECT 1 FROM model_provider LIMIT 1"))
            # Readiness follows the migration head: an unmigrated model_call would
            # otherwise fail every call with an opaque internal error.
            connection.execute(text("SELECT execution FROM model_call LIMIT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Database or migration unavailable") from exc
    return Health()


@app.get("/v1/demo/overview", response_model=DemoOverview, operation_id="demo_overview")
def demo_overview(
    response: Response, session: Annotated[Session, Depends(get_session)]
) -> DemoOverview:
    # Opt-in fixture endpoint; this never accepts a tenant or a user-supplied query.
    if not get_settings().compass_demo_enabled:
        raise HTTPException(status_code=404, detail="Demo disabled")
    response.headers["Cache-Control"] = "no-store"
    try:
        row = session.execute(
            select(
                func.min(DemoSale.day),
                func.max(DemoSale.day),
                func.sum(DemoSale.revenue_minor),
                func.sum(DemoSale.orders),
                func.count(),
            ).select_from(DemoSale)
        ).one()
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Demo database unavailable") from exc
    start, end, revenue, orders, days = row
    if not days:
        raise HTTPException(status_code=503, detail="Run the demo seed first")
    return DemoOverview(
        start_date=start, end_date=end, revenue_minor=revenue, orders=orders, days=days
    )
