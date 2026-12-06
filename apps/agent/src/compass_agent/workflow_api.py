"""Owner-scoped workflow asset, draft and management API."""

from __future__ import annotations

from typing import NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from compass_agent.model_api import ModelAPIError, tenant_chat
from compass_agent.schemas import (
    TrustedContext,
    WorkflowAssetPage,
    WorkflowAssetPatch,
    WorkflowAssetView,
    WorkflowDraftConfirm,
    WorkflowDraftView,
)
from compass_agent.workflows.assets import WorkflowAssetError, WorkflowAssets
from compass_agent.workflows.drafts import WorkflowDrafts

router = APIRouter(prefix="/v1/analysis/workflows", tags=["workflows"])


def _assets(request: Request) -> WorkflowAssets:
    value = getattr(request.app.state, "workflow_assets", None)
    if value is None:
        raise ModelAPIError("unavailable", message="工作流资产服务尚未就绪。")
    return value


def _drafts(request: Request) -> WorkflowDrafts:
    value = getattr(request.app.state, "workflow_drafts", None)
    if value is None:
        raise ModelAPIError("unavailable", message="工作流保存邀请服务尚未就绪。")
    return value


def _raise(error: WorkflowAssetError) -> NoReturn:
    code = "validation_failed" if error.code.startswith("invalid_") else error.code
    raise ModelAPIError(code, message=error.message) from error


@router.get("", response_model=WorkflowAssetPage)
def list_assets(
    request: Request,
    response: Response,
    context: TrustedContext = Depends(tenant_chat),
    active_only: bool = Query(default=False),
    cursor: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=20, ge=1, le=20),
) -> WorkflowAssetPage:
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return _assets(request).list(context, active_only=active_only, cursor=cursor, limit=limit)
    except WorkflowAssetError as exc:
        _raise(exc)


@router.get("/drafts/{draft_id}", response_model=WorkflowDraftView)
def get_draft(
    request: Request,
    draft_id: UUID,
    response: Response,
    context: TrustedContext = Depends(tenant_chat),
) -> WorkflowDraftView:
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return _drafts(request).get(context, draft_id)
    except WorkflowAssetError as exc:
        _raise(exc)


@router.post("/drafts/{draft_id}/confirm", response_model=WorkflowAssetView)
def confirm_draft(
    request: Request,
    draft_id: UUID,
    payload: WorkflowDraftConfirm,
    response: Response,
    context: TrustedContext = Depends(tenant_chat),
) -> WorkflowAssetView:
    response.headers["Cache-Control"] = "private, no-store"
    try:
        draft = _drafts(request).get(context, draft_id)
        return _assets(request).save(
            context,
            name=payload.name,
            source=draft.script_source,
            entry_contract=draft.entry_contract,
        )
    except WorkflowAssetError as exc:
        _raise(exc)


@router.get("/{asset_id}", response_model=WorkflowAssetView)
def get_asset(
    request: Request,
    asset_id: UUID,
    response: Response,
    context: TrustedContext = Depends(tenant_chat),
) -> WorkflowAssetView:
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return _assets(request).get(context, asset_id)
    except WorkflowAssetError as exc:
        _raise(exc)


@router.patch("/{asset_id}", response_model=WorkflowAssetView)
def patch_asset(
    request: Request,
    asset_id: UUID,
    payload: WorkflowAssetPatch,
    response: Response,
    context: TrustedContext = Depends(tenant_chat),
) -> WorkflowAssetView:
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return _assets(request).patch(context, asset_id, payload)
    except WorkflowAssetError as exc:
        _raise(exc)


__all__ = ["router"]
