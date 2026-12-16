"""第 22 课企业语义治理 Agent HTTP 路由：受管绑定试算与 Chat 指标保存建议卡。

端点清单：
- ``POST /v1/semantic/trial``：供 Web 管理台在提交数据审批前对可执行绑定执行真实只读库试算；
- ``GET /v1/analysis/runs/{run_id}/semantic-results``：读取本 Run 回答下方的可勾选指标保存建议；
- ``POST /v1/analysis/runs/{run_id}/semantic-results``：逐项确认保存为草稿或点击暂不保存
  （支持幂等重试）。
"""

from __future__ import annotations

import asyncio
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from compass_agent.api.models import require, trusted_context
from compass_agent.api.runs import RunContext
from compass_agent.api.sessions import Runtime
from compass_agent.data_connections.connections import DataConnections
from compass_agent.database import get_engine
from compass_agent.models.errors import ModelError
from compass_agent.schemas import (
    ModelErrorResponse,
    SemanticResultActionRequest,
    SemanticResultActionResponse,
    SemanticResultsListResponse,
    SemanticTrialRequest,
    SemanticTrialResponse,
    TrustedContext,
)
from compass_agent.semantic.client import WebSemanticClient
from compass_agent.semantic.decisions import SemanticDecisionService
from compass_agent.semantic.execution import SemanticMetricExecutor
from compass_agent.semantic.offers import SemanticOfferStore
from compass_agent.settings import get_settings

router = APIRouter(
    prefix="/v1",
    tags=["semantic"],
    responses={
        401: {"model": ModelErrorResponse},
        403: {"model": ModelErrorResponse},
        404: {"model": ModelErrorResponse},
        409: {"model": ModelErrorResponse},
        422: {"model": ModelErrorResponse},
        503: {"model": ModelErrorResponse},
    },
)


def _build_decision_service(request: Request) -> SemanticDecisionService:
    """构造绑定当前持久化引擎与 Web 内部协议的语义决策服务。"""
    settings = get_settings()
    service = getattr(request.app.state, "durable_runtime", None)
    engine = service.store.engine if service is not None else get_engine()
    key = settings.compass_runtime_state_key.get_secret_value()
    if not key:
        raise ModelError("runtime_unavailable", 503)
    return SemanticDecisionService(
        web_client=WebSemanticClient.from_settings(settings),
        offer_store=SemanticOfferStore(engine, key),
    )


@router.post(
    "/semantic/trial",
    response_model=SemanticTrialResponse,
    operation_id="semantic_binding_trial",
)
async def run_semantic_trial(
    body: SemanticTrialRequest,
    context: Annotated[TrustedContext, Depends(trusted_context)],
    response: Response,
) -> SemanticTrialResponse:
    """在当前工作区受管只读数据库连接上校验并执行绑定试算，返回实测汇总值与状态。"""
    require(context, {"chat", "manage"}, "tenant")
    settings = get_settings()
    engine = get_engine()
    executor = SemanticMetricExecutor(
        WebSemanticClient.from_settings(settings),
        DataConnections(engine, settings),
    )
    outcome = await executor.run_trial(
        principal=context,
        connection_id=body.connection_id,
        sql_body=body.sql_body,
        target_hash=body.target_hash,
        param_schema=body.param_schema,
        access_requirements=body.access_requirements,
        params=body.params,
    )
    response.headers["Cache-Control"] = "no-store"
    return SemanticTrialResponse.model_validate(outcome)


@router.get(
    "/analysis/runs/{run_id}/semantic-results",
    response_model=SemanticResultsListResponse,
    operation_id="list_run_semantic_results",
)
async def list_run_semantic_results(
    run_id: UUID,
    context: RunContext,
    service: Runtime,
    request: Request,
    response: Response,
) -> SemanticResultsListResponse:
    """读取指定 Run 下属于当前用户的待保存指标建议卡列表（最多 3 项）。"""
    await service.access.check(context)
    # 校验该 Run 归属于当前用户与租户/工作区（防跨用户越权探测）
    await asyncio.to_thread(service.store.read_run, run_id, context)
    decisions = _build_decision_service(request)
    items = await asyncio.to_thread(
        decisions.list_run_suggestions,
        principal=context,
        run_id=run_id,
    )
    response.headers["Cache-Control"] = "no-store"
    return SemanticResultsListResponse.model_validate({"runId": str(run_id), "items": items})


@router.post(
    "/analysis/runs/{run_id}/semantic-results",
    response_model=SemanticResultActionResponse,
    operation_id="act_on_run_semantic_result",
)
async def act_on_run_semantic_result(
    run_id: UUID,
    body: SemanticResultActionRequest,
    context: RunContext,
    service: Runtime,
    request: Request,
    response: Response,
) -> SemanticResultActionResponse:
    """逐项确认保存某条建议为指标草稿或标记暂不保存（支持失败单项独立重试与幂等返回）。"""
    await service.access.check(context)
    await asyncio.to_thread(service.store.read_run, run_id, context)
    decisions = _build_decision_service(request)
    outcome = await decisions.handle_suggestion_action(
        principal=context,
        run_id=run_id,
        offer_id=body.offer_id,
        action=body.action,
        fields_override=body.fields,
        request_key=body.request_key,
    )
    response.headers["Cache-Control"] = "no-store"
    return SemanticResultActionResponse.model_validate(outcome)
