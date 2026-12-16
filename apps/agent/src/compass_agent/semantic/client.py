"""Agent -> Web 内部语义协议客户端（POST /api/internal/semantic/{op}）。

设计要点：
- 仅传递服务端权威可信上下文 ``TrustedContext``，使用 ``COMPASS_AGENT_SERVICE_TOKEN`` 认证；
- 瞬时网络或 5xx 故障有界重试 1 次，鉴权失败（401/403）或冲突（409）直接 Fail-Closed
  抛出 ``ModelError``；
- 禁止吞错放行，确保 Web 是语义定义、权限与撤销状态的唯一实时权威源。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from compass_agent.models.errors import ModelError
from compass_agent.schemas import TrustedContext

logger = logging.getLogger(__name__)


class WebSemanticClient:
    """面向 Web 内部语义注册表 HTTP 契约的轻量异步客户端。"""

    def __init__(
        self,
        base_url: str,
        service_token: str,
        *,
        timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = service_token
        self._timeout = timeout_seconds
        self._transport = transport

    @classmethod
    def from_settings(cls, settings: Any) -> WebSemanticClient:
        """从全局 Settings 构造指向 Web 内部语义接口的客户端。"""
        return cls(
            str(getattr(settings, "semantic_internal_base_url", "") or ""),
            str(getattr(settings, "compass_agent_service_token", "") or ""),
        )

    def _context_envelope(self, principal: TrustedContext) -> dict[str, Any]:
        if principal.scope.kind != "tenant":
            raise ModelError("semantic_access_denied", 403)
        return {
            "actor_user_id": str(principal.actor_user_id),
            "scope": {
                "kind": "tenant",
                "tenant_id": str(principal.scope.tenant_id),
                "workspace_id": str(principal.scope.workspace_id),
            },
        }

    async def call(
        self,
        op: str,
        principal: TrustedContext,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """调用指定内部语义操作，自动处理服务鉴权与瞬时 5xx 单次重试。"""
        if not self._base_url or not self._token:
            raise ModelError("semantic_unavailable", 503)

        url = f"{self._base_url}/{op}"
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
        }
        body = {"context": self._context_envelope(principal), "payload": payload or {}}

        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                async with httpx.AsyncClient(
                    timeout=self._timeout,
                    trust_env=False,
                    transport=self._transport,
                ) as client:
                    resp = await client.post(url, headers=headers, json=body)
            except (httpx.HTTPError, OSError) as exc:
                last_exc = exc
                if attempt == 0:
                    await asyncio.sleep(0.15)
                    continue
                logger.warning("semantic.web_call_failed op=%s err=%s", op, type(exc).__name__)
                raise ModelError("semantic_unavailable", 503) from None

            if resp.status_code == 200:
                data = resp.json()
                return data if isinstance(data, dict) else {"value": data}

            if resp.status_code >= 500 and attempt == 0:
                await asyncio.sleep(0.15)
                continue

            err_body: dict[str, Any] = {}
            try:
                parsed = resp.json()
                if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
                    err_body = parsed["error"]
            except ValueError:
                pass

            if resp.status_code in {401, 403}:
                raise ModelError("semantic_access_denied", 403)
            if resp.status_code == 404:
                raise ModelError("not_found", 404)
            if resp.status_code == 409:
                raise ModelError("version_conflict", 409)
            if resp.status_code == 422:
                raise ModelError(
                    str(err_body.get("code") or "semantic_invalid_parameters"),
                    422,
                )
            logger.warning("semantic.web_call_status op=%s status=%s", op, resp.status_code)
            raise ModelError("semantic_unavailable", 503)

        raise ModelError("semantic_unavailable", 503) from last_exc

    async def manifest(self, principal: TrustedContext) -> dict[str, Any]:
        return await self.call("manifest", principal, {})

    async def context(
        self,
        principal: TrustedContext,
        *,
        question: str,
        pinned_release_ids: list[str] | None = None,
        max_matched: int = 8,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"question": question, "maxMatched": max_matched}
        if pinned_release_ids:
            payload["pinnedReleaseIds"] = pinned_release_ids
        return await self.call("context", principal, payload)

    async def glossary(
        self,
        principal: TrustedContext,
        *,
        pinned_release_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if pinned_release_ids:
            payload["pinnedReleaseIds"] = pinned_release_ids
        return await self.call("glossary", principal, payload)

    async def search(
        self,
        principal: TrustedContext,
        *,
        query: str,
        kinds: list[str] | None = None,
        domain: str | None = None,
        scope_filter: str | None = None,
        offset: int = 0,
        limit: int = 12,
        pinned_release_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"query": query, "offset": offset, "limit": limit}
        if kinds:
            payload["kinds"] = kinds
        if domain:
            payload["domain"] = domain
        if scope_filter:
            payload["scopeFilter"] = scope_filter
        if pinned_release_ids:
            payload["pinnedReleaseIds"] = pinned_release_ids
        return await self.call("search", principal, payload)

    async def definition(
        self,
        principal: TrustedContext,
        *,
        asset_id: str,
        version_id: str | None = None,
        pinned_release_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"assetId": asset_id}
        if version_id:
            payload["versionId"] = version_id
        if pinned_release_ids:
            payload["pinnedReleaseIds"] = pinned_release_ids
        return await self.call("definition", principal, payload)

    async def resolve(
        self,
        principal: TrustedContext,
        *,
        mention: str,
        metric_id: str | None = None,
        dimensions: list[str] | None = None,
        parameters: dict[str, Any] | None = None,
        historical_as_of: str | None = None,
        pinned_release_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"mention": mention}
        if metric_id:
            payload["metricId"] = metric_id
        if dimensions:
            payload["dimensions"] = dimensions
        if parameters:
            payload["parameters"] = parameters
        if historical_as_of:
            payload["historicalAsOf"] = historical_as_of
        if pinned_release_ids:
            payload["pinnedReleaseIds"] = pinned_release_ids
        return await self.call("resolve", principal, payload)

    async def binding(
        self,
        principal: TrustedContext,
        *,
        asset_id: str,
        version_id: str,
        binding_id: str,
        pinned_release_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "assetId": asset_id,
            "versionId": version_id,
            "bindingId": binding_id,
        }
        if pinned_release_ids:
            payload["pinnedReleaseIds"] = pinned_release_ids
        return await self.call("binding", principal, payload)

    async def verify_access(
        self,
        principal: TrustedContext,
        *,
        refs: list[dict[str, Any]],
        pinned_release_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"refs": refs}
        if pinned_release_ids:
            payload["pinnedReleaseIds"] = pinned_release_ids
        return await self.call("verify-access", principal, payload)

    async def draft_check(
        self,
        principal: TrustedContext,
        *,
        name: str,
        code: str | None = None,
        formula: str | None = None,
        aliases: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"name": name}
        if code:
            payload["code"] = code
        if formula:
            payload["formula"] = formula
        if aliases:
            payload["aliases"] = aliases
        return await self.call("draft-check", principal, payload)

    async def result_draft(
        self,
        principal: TrustedContext,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        return await self.call("result-draft", principal, payload)

    async def revision_lookup(self, principal: TrustedContext, query: str) -> dict[str, Any]:
        return await self.call("revision-lookup", principal, {"query": query})

    async def revision_preview(
        self,
        principal: TrustedContext,
        asset_id: str,
        proposed_fields: dict[str, Any],
    ) -> dict[str, Any]:
        return await self.call(
            "revision-preview",
            principal,
            {"assetId": asset_id, "proposedFields": proposed_fields},
        )

    async def revision_save(
        self,
        principal: TrustedContext,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        return await self.call("revision-save", principal, payload)

    async def review_change(self, principal: TrustedContext, version_id: str) -> dict[str, Any]:
        return await self.call("review-change", principal, {"versionId": version_id})

    async def submit_change(
        self,
        principal: TrustedContext,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        return await self.call("submit-change", principal, payload)
