"""PromptOps 平台管理员专用 API（13 个端点，统一前缀 /v1/promptops）。

安全边界：
- 仅接受携带有效服务令牌与
  ``TrustedContext(purpose="promptops_manage", scope=platform)`` 的 BFF 请求；
- 所有写命令经由 ``PromptOpsService`` 在 ``prompt_head`` 行锁内串行化提交并记录幂等回执；
- 响应头统一附带 ``Cache-Control: private, no-store``。
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from starlette.concurrency import run_in_threadpool

from compass_agent.api.models import require, trusted_context
from compass_agent.database import get_engine
from compass_agent.promptops.imports import ImportChoice
from compass_agent.promptops.service import PromptOpsService, ReleaseTarget
from compass_agent.schemas import (
    ModelErrorResponse,
    PromptDraft,
    PromptDraftFromVersion,
    PromptFileDetail,
    PromptHistory,
    PromptImport,
    PromptImportPreview,
    PromptImportPreviewInput,
    PromptReceipt,
    PromptRelease,
    PromptReleasePreview,
    PromptReleaseTarget,
    PromptRendered,
    PromptRenderInput,
    PromptSnapshot,
    PromptSnapshots,
    PromptTree,
    TrustedContext,
)

router = APIRouter(
    prefix="/v1/promptops",
    tags=["promptops"],
    responses={
        401: {"model": ModelErrorResponse},
        403: {"model": ModelErrorResponse},
        404: {"model": ModelErrorResponse},
        409: {"model": ModelErrorResponse},
        413: {"model": ModelErrorResponse},
        422: {"model": ModelErrorResponse},
        503: {"model": ModelErrorResponse},
    },
)


def _admin_context(context: Annotated[TrustedContext, Depends(trusted_context)]) -> TrustedContext:
    require(context, {"promptops_manage"}, "platform")
    return context


AdminContext = Annotated[TrustedContext, Depends(_admin_context)]


def _service() -> PromptOpsService:
    return PromptOpsService(get_engine())


@router.get("/tree", response_model=PromptTree, operation_id="promptops_tree")
async def get_tree(
    _context: AdminContext,
    prefix: str | None = Query(default=None, max_length=240),
    q: str | None = Query(default=None, max_length=120),
    cursor: str | None = Query(default=None, max_length=240),
    limit: int = Query(default=100, ge=1, le=500),
) -> PromptTree:
    svc = _service()
    data = await run_in_threadpool(svc.tree, prefix=prefix, q=q, cursor=cursor, limit=limit)
    return PromptTree.model_validate(data)


@router.get("/file", response_model=PromptFileDetail, operation_id="promptops_file")
async def get_file(
    _context: AdminContext,
    path: str = Query(min_length=1, max_length=240),
    version: int | None = Query(default=None, ge=1),
) -> PromptFileDetail:
    svc = _service()
    data = await run_in_threadpool(svc.file_detail, path, version=version)
    return PromptFileDetail.model_validate(data)


@router.get("/history", response_model=PromptHistory, operation_id="promptops_history")
async def get_history(
    _context: AdminContext,
    path: str = Query(min_length=1, max_length=240),
    cursor: int | None = Query(default=None, ge=1),
    limit: int = Query(default=30, ge=1, le=100),
) -> PromptHistory:
    svc = _service()
    data = await run_in_threadpool(svc.history, path, cursor=cursor, limit=limit)
    return PromptHistory.model_validate(data)


@router.get("/snapshots", response_model=PromptSnapshots, operation_id="promptops_snapshots")
async def get_snapshots(
    _context: AdminContext,
    cursor: int | None = Query(default=None, ge=1),
    limit: int = Query(default=30, ge=1, le=100),
) -> PromptSnapshots:
    svc = _service()
    data = await run_in_threadpool(svc.snapshots, cursor=cursor, limit=limit)
    return PromptSnapshots.model_validate(data)


@router.get("/snapshot", response_model=PromptSnapshot, operation_id="promptops_snapshot")
async def get_snapshot(
    _context: AdminContext,
    snapshot_no: int = Query(ge=1),
    cursor: str | None = Query(default=None, max_length=240),
    limit: int = Query(default=100, ge=1, le=500),
) -> PromptSnapshot:
    svc = _service()
    data = await run_in_threadpool(svc.snapshot_detail, snapshot_no, cursor=cursor, limit=limit)
    return PromptSnapshot.model_validate(data)


@router.post("/file-draft", response_model=PromptReceipt, operation_id="promptops_file_draft")
async def post_file_draft(body: PromptDraft, context: AdminContext) -> PromptReceipt:
    svc = _service()
    data = await run_in_threadpool(
        svc.save_draft,
        path=body.path,
        body=body.body,
        expected_edit_rev=body.expected_edit_rev,
        base_epoch=body.base_epoch,
        request_id=body.request_id,
        actor_id=context.actor_user_id,
    )
    return PromptReceipt.model_validate(data)


@router.post(
    "/draft-from-version",
    response_model=PromptReceipt,
    operation_id="promptops_draft_from_version",
)
async def post_draft_from_version(
    body: PromptDraftFromVersion, context: AdminContext
) -> PromptReceipt:
    svc = _service()
    data = await run_in_threadpool(
        svc.draft_from_version,
        path=body.path,
        version=body.version,
        expected_edit_rev=body.expected_edit_rev,
        base_epoch=body.base_epoch,
        request_id=body.request_id,
        actor_id=context.actor_user_id,
    )
    return PromptReceipt.model_validate(data)


@router.post(
    "/render-preview",
    response_model=PromptRendered,
    operation_id="promptops_render_preview",
)
async def post_render_preview(body: PromptRenderInput, _context: AdminContext) -> PromptRendered:
    svc = _service()
    data = await run_in_threadpool(
        svc.render_preview,
        path=body.path,
        body=body.body,
        version=body.version,
        variables=body.variables,
    )
    return PromptRendered.model_validate(data)


@router.post(
    "/import-preview",
    response_model=PromptImportPreview,
    operation_id="promptops_import_preview",
)
async def post_import_preview(
    body: PromptImportPreviewInput, _context: AdminContext
) -> PromptImportPreview:
    svc = _service()
    data = await run_in_threadpool(
        svc.import_preview, include_conflict_bodies=body.include_conflict_bodies
    )
    return PromptImportPreview.model_validate(data)


@router.post("/import", response_model=PromptReceipt, operation_id="promptops_import")
async def post_import(body: PromptImport, context: AdminContext) -> PromptReceipt:
    svc = _service()
    choices = [
        ImportChoice(
            path=c.path,
            expected_edit_rev=c.expected_edit_rev,
            resolution=c.resolution,
            merged_body=c.merged_body,
        )
        for c in body.choices
    ]
    data = await run_in_threadpool(
        svc.commit_import,
        package_digest=body.package_digest,
        choices=choices,
        request_id=body.request_id,
        actor_id=context.actor_user_id,
    )
    return PromptReceipt.model_validate(data)


@router.post(
    "/release-preview",
    response_model=PromptReleasePreview,
    operation_id="promptops_release_preview",
)
async def post_release_preview(
    body: PromptReleaseTarget, _context: AdminContext
) -> PromptReleasePreview:
    svc = _service()
    target = ReleaseTarget(kind=body.kind, path=body.path, snapshot_no=body.snapshot_no)
    data = await run_in_threadpool(svc.release_preview, target)
    return PromptReleasePreview.model_validate(data)


@router.post("/releases", response_model=PromptReceipt, operation_id="promptops_releases")
async def post_releases(body: PromptRelease, context: AdminContext) -> PromptReceipt:
    svc = _service()
    target = ReleaseTarget(
        kind=body.target.kind,
        path=body.target.path,
        snapshot_no=body.target.snapshot_no,
    )
    data = await run_in_threadpool(
        svc.commit_release,
        target=target,
        confirmation_hash=body.confirmation_hash,
        note=body.note,
        request_id=body.request_id,
        actor_id=context.actor_user_id,
    )
    return PromptReceipt.model_validate(data)


@router.get("/commands", response_model=PromptReceipt, operation_id="promptops_commands")
async def get_command(
    context: AdminContext,
    request_id: Annotated[UUID, Query()],
) -> PromptReceipt:
    svc = _service()
    data = await run_in_threadpool(
        svc.get_command, actor_id=context.actor_user_id, request_id=request_id
    )
    return PromptReceipt.model_validate(data)
