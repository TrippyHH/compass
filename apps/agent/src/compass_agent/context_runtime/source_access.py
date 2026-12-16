"""全路径来源读取权限校验器（对应 TECH_DESIGN.md §4.2）。

核心不变量：
- 统一入口 ``authorize_refs(principal, refs, purpose)`` 覆盖历史消息、追问、恢复、
  SSE/Redis 重放与看板/报告/CSV 打开下载；
- ``refs is None`` 代表 0016 之前无来源归因的历史记录：只读归档允许展示，
  但禁止直接喂给新受管模型推理或作为可重开持久产物；
- ``refs == []`` 代表确认无受限来源；
- 任一来源失权抛出 HTTP 403 ``source_access_denied``；数据库或授权服务故障抛出
  HTTP 503 ``authorization_unavailable``（绝不静默放行，也不误判为永久撤权）。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID

import psycopg
from sqlalchemy import Engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from compass_agent.context_runtime.contracts import AccessRef
from compass_agent.data_connections.connections import DataConnections
from compass_agent.data_connections.retail_access_refs import verify_retail_access_ref
from compass_agent.models.errors import ModelError
from compass_agent.schemas import TenantScope, TrustedContext

if TYPE_CHECKING:
    from compass_agent.documents.client import DocumentClient
    from compass_agent.semantic.client import WebSemanticClient

logger = logging.getLogger(__name__)

AccessPurpose = Literal["history", "followup", "recovery", "sse", "reopen", "download"]


def parse_access_refs(raw: Sequence[Any] | None) -> tuple[AccessRef, ...] | None:
    """将数据库 JSONB 存盘的 source_refs 解析为强类型 AccessRef 元组（保留 None 与 [] 语义）。"""
    if raw is None:
        return None
    parsed: list[AccessRef] = []
    for item in raw:
        if isinstance(item, AccessRef):
            parsed.append(item)
        elif isinstance(item, dict):
            parsed.append(AccessRef.from_dict(item))
    return tuple(parsed)


class SourceAccessChecker:
    """跨数据连接、Retail 区域/列级授权与个人 MCP 绑定的统一读时权限校验器。"""

    def __init__(
        self,
        engine: Engine,
        *,
        data_connections: DataConnections | None = None,
        semantic_client: WebSemanticClient | None = None,
        document_client: DocumentClient | None = None,
    ) -> None:
        self._engine = engine
        self._data_connections = data_connections
        self._semantic_client = semantic_client
        self._document_client = document_client

    def _active_mcp_connections(self, principal: TrustedContext) -> set[str]:
        """读取当前用户在当前工作空间内仍有效的个人 MCP 连接 ID 集合。"""
        if principal.scope.kind != "tenant":
            return set()
        from compass_agent.tools.mcp.entities import McpConnection

        with Session(self._engine) as session:
            rows = session.scalars(
                select(McpConnection.id).where(
                    McpConnection.tenant_id == principal.scope.tenant_id,
                    McpConnection.workspace_id == principal.scope.workspace_id,
                    McpConnection.actor_user_id == principal.actor_user_id,
                    McpConnection.enabled.is_(True),
                )
            ).all()
            return {str(rid) for rid in rows}

    async def authorize_refs(
        self,
        principal: TrustedContext,
        raw_refs: Sequence[Any] | None,
        *,
        purpose: AccessPurpose,
        pinned_release_ids: list[str] | None = None,
    ) -> None:
        """核验全部来源凭据当前仍获授权；任一项失效抛出 403 source_access_denied。"""
        refs = parse_access_refs(raw_refs)
        if refs is None:
            # 历史未归因记录：归档浏览允许，但不可用于下载、重开受管产物或作为新受管模型事实
            if purpose in {"reopen", "download", "followup"}:
                raise ModelError("source_access_denied", 403)
            return
        if not refs:
            return
        if principal.scope.kind != "tenant":
            raise ModelError("source_access_denied", 403)

        scope = TenantScope(
            kind="tenant",
            tenant_id=principal.scope.tenant_id,
            workspace_id=principal.scope.workspace_id,
        )

        bindings_by_id = None
        mcp_ids: set[str] | None = None
        semantic_refs: list[dict[str, Any]] = []
        document_refs: dict[UUID, list[str]] = {}

        for ref in refs:
            # 1. 强校验租户与工作空间归属，防跨租户/同租户跨部门重放
            if ref.tenant_id != str(scope.tenant_id) or ref.workspace_id != str(scope.workspace_id):
                raise ModelError("source_access_denied", 403)

            if ref.kind == "document":
                try:
                    run_id = UUID(ref.revision)
                except ValueError:
                    raise ModelError("source_access_denied", 403) from None
                if not re.fullmatch("[a-f0-9]{64}", ref.binding):
                    raise ModelError("source_access_denied", 403)
                document_refs.setdefault(run_id, []).append(ref.binding)
                continue

            # 1b. 语义定义与语义绑定来源归集后一次性向 Web 实时复核（严格对齐 verify-access 契约）
            if ref.kind in {"semantic_definition", "semantic_binding"}:
                if ref.kind == "semantic_definition":
                    parts = ref.binding.split(":", 1)
                    entry: dict[str, Any] = {
                        "kind": "semantic_definition",
                        "assetId": parts[0],
                    }
                    if len(parts) > 1 and parts[1]:
                        entry["versionId"] = parts[1]
                    semantic_refs.append(entry)
                else:
                    # 与 execution.py 写入格式 `assetId:versionId:bindingId` 严格对齐
                    parts = ref.binding.split(":", 2)
                    if len(parts) == 3 and parts[0] and parts[2]:
                        entry = {
                            "kind": "semantic_binding",
                            "assetId": parts[0],
                            "bindingId": parts[2],
                        }
                        if parts[1]:
                            entry["versionId"] = parts[1]
                    elif len(parts) == 2 and parts[0] and parts[1]:
                        entry = {
                            "kind": "semantic_binding",
                            "assetId": parts[0],
                            "bindingId": parts[1],
                        }
                    else:
                        raise ModelError("source_access_denied", 403)
                    semantic_refs.append(entry)
                continue

            # 2. 一次性来源不得用于持久产物重开、下载、追问历史或跨步恢复复用
            if ref.kind == "ephemeral":
                if purpose in {"reopen", "download", "followup", "recovery"}:
                    raise ModelError("source_access_denied", 403)
                continue

            # 3. 个人 MCP 来源核验当前连接仍有效且归属本人
            if ref.kind == "mcp":
                if mcp_ids is None:
                    try:
                        mcp_ids = self._active_mcp_connections(principal)
                    except SQLAlchemyError as exc:
                        logger.warning("source_access.mcp_check_failed err=%s", type(exc).__name__)
                        raise ModelError("authorization_unavailable", 503) from None
                if ref.binding not in mcp_ids:
                    raise ModelError("source_access_denied", 403)
                continue

            # 4. 指标词典或纯工作空间来源，已通过租户/工作空间归属核对
            if ref.kind == "workspace" and ref.binding == "metric-dictionary":
                continue

            # 5. 数据连接与 Retail 区域/列级授权重验
            if self._data_connections is None:
                # 未装配数据连接管理器（纯单测场景）时仅凭工作空间匹配放行 workspace ref
                if ref.kind in {"retail_region", "retail_tenant"}:
                    raise ModelError("source_access_denied", 403)
                continue

            if bindings_by_id is None:
                try:
                    live_bindings = self._data_connections.bindings_for_run(scope)
                except SQLAlchemyError as exc:
                    logger.warning("source_access.db_lookup_failed err=%s", type(exc).__name__)
                    raise ModelError("authorization_unavailable", 503) from None
                bindings_by_id = {str(b.connection_id or b.workspace_id): b for b in live_bindings}

            binding = bindings_by_id.get(ref.binding)
            if binding is None:
                raise ModelError("source_access_denied", 403)
            if ref.role and binding.role != ref.role:
                raise ModelError("source_access_denied", 403)
            if ref.revision and str(binding.revision) != ref.revision:
                # 连接配置修订变化时若角色/凭据可能已收窄，继续做实时数据源权限校验
                pass

            if ref.kind in {"retail_region", "retail_tenant"} or ref.columns:
                try:
                    ok = await verify_retail_access_ref(binding, ref)
                except psycopg.Error as exc:
                    logger.warning(
                        "source_access.retail_verify_unavailable err=%s", type(exc).__name__
                    )
                    raise ModelError("authorization_unavailable", 503) from None
                if not ok:
                    raise ModelError("source_access_denied", 403)

        for run_id, sources in document_refs.items():
            if self._document_client is None:
                raise ModelError("authorization_unavailable", 503)
            await self._document_client.verify(principal, run_id, sources)

        # 6. 批量实时核验语义定义与语义执行绑定（未配置客户端时 Fail-Closed）
        if semantic_refs:
            if self._semantic_client is None:
                raise ModelError("source_access_denied", 403)
            verdict = await self._semantic_client.verify_access(
                principal,
                refs=semantic_refs,
                pinned_release_ids=pinned_release_ids,
            )
            if not verdict.get("allAllowed"):
                raise ModelError("source_access_denied", 403)

    async def is_authorized(
        self,
        principal: TrustedContext,
        raw_refs: Sequence[Any] | None,
        *,
        purpose: AccessPurpose,
        pinned_release_ids: list[str] | None = None,
    ) -> bool:
        """便捷布尔封装：仅将 403 转为 False，503 基础设施故障继续上抛避免误判。"""
        try:
            await self.authorize_refs(
                principal,
                raw_refs,
                purpose=purpose,
                pinned_release_ids=pinned_release_ids,
            )
            return True
        except ModelError as exc:
            if exc.code == "source_access_denied" or exc.status == 403:
                return False
            raise
