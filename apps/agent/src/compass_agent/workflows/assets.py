"""Owner-scoped workflow assets: save, list, inspect and version metadata."""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal, cast
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from compass_agent.models.entities import WorkflowAsset
from compass_agent.schemas import (
    TenantScope,
    TrustedContext,
    WorkflowAssetPage,
    WorkflowAssetPatch,
    WorkflowAssetView,
)

MAX_SCRIPT_BYTES = 16384
PAGE_SIZE = 20


class WorkflowAssetError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or "工作流资产操作未能完成。"
        super().__init__(code)


def scope_of(context: TrustedContext) -> tuple[UUID, UUID, UUID]:
    scope = context.scope
    if not isinstance(scope, TenantScope):
        raise WorkflowAssetError("forbidden", "需要租户与工作区范围。")
    return scope.tenant_id, scope.workspace_id, context.actor_user_id


def normalize_source(source: str) -> str:
    if not isinstance(source, str):
        raise WorkflowAssetError("invalid_source", "脚本必须是文本。")
    text = source.replace("\r\n", "\n").replace("\r", "\n")
    encoded = text.encode("utf-8")
    if not 1 <= len(encoded) <= MAX_SCRIPT_BYTES:
        raise WorkflowAssetError("invalid_source", "脚本长度需要在 1～16384 字节之间。")
    return text


def normalize_name(name: str) -> str:
    value = (name or "").strip()
    if not 1 <= len(value) <= 80:
        raise WorkflowAssetError("invalid_name", "名称需要 1～80 个字符。")
    return value


def source_digest(source: str) -> bytes:
    return sha256(source.encode("utf-8")).digest()


def view(asset: WorkflowAsset) -> WorkflowAssetView:
    return WorkflowAssetView(
        asset_id=asset.asset_id,
        name=asset.name,
        status=cast(Literal["active", "disabled"], asset.status),
        definition_version=asset.definition_version,
        runner_api_version=asset.runner_api_version,
        entry_contract=asset.entry_contract,
        script_source=asset.script_source,
        metadata_revision=asset.metadata_revision,
        created_at=asset.created_at,
        updated_at=asset.updated_at,
    )


class WorkflowAssets:
    def __init__(self, engine) -> None:
        self.engine = engine

    def _session(self) -> Session:
        return Session(self.engine)

    def save(
        self,
        context: TrustedContext,
        *,
        name: str,
        source: str,
        entry_contract: str,
    ) -> WorkflowAssetView:
        tenant_id, workspace_id, owner_id = scope_of(context)
        source = normalize_source(source)
        name = normalize_name(name)
        contract = entry_contract.strip()
        if not contract:
            raise WorkflowAssetError("invalid_contract", "入口契约不能为空。")
        digest = source_digest(source)
        with self._session() as session:
            existing = session.scalar(
                select(WorkflowAsset).where(
                    WorkflowAsset.tenant_id == tenant_id,
                    WorkflowAsset.workspace_id == workspace_id,
                    WorkflowAsset.owner_user_id == owner_id,
                    WorkflowAsset.runner_api_version == 1,
                    WorkflowAsset.entry_contract == contract,
                    WorkflowAsset.script_sha256 == digest,
                )
            )
            if existing is not None:
                return view(existing)
            asset = WorkflowAsset(
                asset_id=uuid4(),
                tenant_id=tenant_id,
                workspace_id=workspace_id,
                owner_user_id=owner_id,
                name=name,
                status="active",
                definition_version=1,
                runner_api_version=1,
                entry_contract=contract,
                script_source=source,
                script_sha256=digest,
                metadata_revision=1,
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
            session.add(asset)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                existing = session.scalar(
                    select(WorkflowAsset).where(
                        WorkflowAsset.tenant_id == tenant_id,
                        WorkflowAsset.workspace_id == workspace_id,
                        WorkflowAsset.owner_user_id == owner_id,
                        WorkflowAsset.runner_api_version == 1,
                        WorkflowAsset.entry_contract == contract,
                        WorkflowAsset.script_sha256 == digest,
                    )
                )
                if existing is None:
                    raise WorkflowAssetError("conflict", "同一脚本已存在，请重新加载。") from None
                return view(existing)
            session.refresh(asset)
            return view(asset)

    def list(
        self,
        context: TrustedContext,
        *,
        active_only: bool = False,
        limit: int = PAGE_SIZE,
        cursor: str | None = None,
    ) -> WorkflowAssetPage:
        tenant_id, workspace_id, owner_id = scope_of(context)
        limit = max(1, min(PAGE_SIZE, limit))
        with self._session() as session:
            query = select(WorkflowAsset).where(
                WorkflowAsset.tenant_id == tenant_id,
                WorkflowAsset.workspace_id == workspace_id,
                WorkflowAsset.owner_user_id == owner_id,
            )
            if active_only:
                query = query.where(WorkflowAsset.status == "active")
            if cursor:
                try:
                    updated_raw, asset_raw = base64.urlsafe_b64decode(cursor).decode().split("|", 1)
                    updated = datetime.fromisoformat(updated_raw)
                    asset_id = UUID(asset_raw)
                except (ValueError, TypeError):
                    raise WorkflowAssetError("invalid_cursor", "分页游标无效。") from None
                query = query.where(
                    (WorkflowAsset.updated_at < updated)
                    | ((WorkflowAsset.updated_at == updated) & (WorkflowAsset.asset_id < asset_id))
                )
            rows = list(
                session.scalars(
                    query.order_by(
                        WorkflowAsset.updated_at.desc(), WorkflowAsset.asset_id.desc()
                    ).limit(limit + 1)
                )
            )
        page = rows[:limit]
        next_cursor = None
        if len(rows) > limit and page:
            last = page[-1]
            next_cursor = base64.urlsafe_b64encode(
                f"{last.updated_at.isoformat()}|{last.asset_id}".encode()
            ).decode()
        return WorkflowAssetPage(items=[view(item) for item in page], next_cursor=next_cursor)

    def get(
        self, context: TrustedContext, asset_id: UUID, *, active_only: bool = False
    ) -> WorkflowAssetView:
        tenant_id, workspace_id, owner_id = scope_of(context)
        with self._session() as session:
            asset = session.scalar(
                select(WorkflowAsset).where(
                    WorkflowAsset.asset_id == asset_id,
                    WorkflowAsset.tenant_id == tenant_id,
                    WorkflowAsset.workspace_id == workspace_id,
                    WorkflowAsset.owner_user_id == owner_id,
                )
            )
            if asset is None or (active_only and asset.status != "active"):
                raise WorkflowAssetError("not_found", "未找到可访问的工作流资产。")
            return view(asset)

    def patch(
        self, context: TrustedContext, asset_id: UUID, patch: WorkflowAssetPatch
    ) -> WorkflowAssetView:
        tenant_id, workspace_id, owner_id = scope_of(context)
        with self._session() as session:
            asset = session.scalar(
                select(WorkflowAsset).where(
                    WorkflowAsset.asset_id == asset_id,
                    WorkflowAsset.tenant_id == tenant_id,
                    WorkflowAsset.workspace_id == workspace_id,
                    WorkflowAsset.owner_user_id == owner_id,
                )
            )
            if asset is None:
                raise WorkflowAssetError("not_found", "未找到可访问的工作流资产。")
            if asset.metadata_revision != patch.metadata_revision:
                raise WorkflowAssetError("conflict", "资产已被更新，请重新加载。")
            if patch.name is not None:
                asset.name = normalize_name(patch.name)
            if patch.status is not None:
                asset.status = patch.status
            asset.metadata_revision += 1
            asset.updated_at = datetime.now(UTC)
            session.commit()
            session.refresh(asset)
            return view(asset)


__all__ = [
    "MAX_SCRIPT_BYTES",
    "WorkflowAssetError",
    "WorkflowAssets",
    "normalize_name",
    "normalize_source",
    "scope_of",
    "view",
]
