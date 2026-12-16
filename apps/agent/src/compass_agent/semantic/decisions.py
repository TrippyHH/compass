"""Chat 口径选择卡、开放查询保存草稿卡与修订确认卡的决策协议与状态复核（TECH_DESIGN §4.2–4.3）。

职责：
1. 在原轮次展示等待卡或提交用户决策前，实时向 Web 复核可见候选或原指标摘要，
   防止撤权/版本漂移后的过期提交；
2. 消费 ``choiceId`` / ``customDefinition`` / ``draftFields`` / ``selectedOfferId``，
   写入 ``semantic_metric_offer`` 或调用 Web ``result-draft`` / ``revision-save`` 落库；
3. 为 ``GET/POST /v1/analysis/runs/{run_id}/semantic-results`` 提供主动建议卡的列表、
   勾选保存与暂不保存操作。
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from compass_agent.models.errors import ModelError
from compass_agent.schemas import TrustedContext
from compass_agent.semantic.client import WebSemanticClient
from compass_agent.semantic.offers import SemanticOfferStore


class SemanticDecisionService:
    """衔接 Durable Wait 决策端点与 Chat 保存建议卡的领域服务。"""

    def __init__(
        self,
        *,
        web_client: WebSemanticClient,
        offer_store: SemanticOfferStore,
    ) -> None:
        self._web = web_client
        self._offers = offer_store

    async def refresh_choice_options(
        self,
        *,
        principal: TrustedContext,
        wait_payload: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """刷新口径选择卡的可选项（剔除已失权或被撤销的候选，确保不泄露已撤权详情）。"""
        mention = str(wait_payload.get("mention") or "")
        pinned = wait_payload.get("pinnedReleaseIds") or None
        if not mention:
            return []
        res = await self._web.resolve(
            principal,
            mention=mention,
            pinned_release_ids=pinned,
        )
        if res.get("status") == "needs_clarification":
            return list(res.get("choices") or [])[:3]
        metric = res.get("metric")
        if isinstance(metric, dict):
            return [
                {
                    "choiceId": f"{metric['assetId']}:{metric['versionId']}",
                    "assetId": metric["assetId"],
                    "versionId": metric["versionId"],
                    "versionNo": metric["versionNo"],
                    "code": metric["code"],
                    "name": metric["name"],
                    "summary": metric.get("summary", ""),
                    "unit": metric.get("unit", ""),
                    "usageScopeName": metric.get("usageScopeName", ""),
                    "hasBinding": bool(metric.get("hasBinding")),
                    "canQuery": bool(metric.get("canQuery")),
                }
            ]
        return []

    async def apply_wait_decision(
        self,
        *,
        principal: TrustedContext,
        session_id: UUID,
        run_id: UUID,
        action_id: str,
        wait_payload: dict[str, Any],
        decision: str,
        choice_id: str | None = None,
        custom_definition: str | None = None,
        draft_fields: dict[str, Any] | None = None,
        selected_offer_id: str | None = None,
    ) -> dict[str, Any]:
        """在恢复原 Run 前复核并持久化用户的语义等待决策（支持 4 类 semanticKind）。"""
        semantic_kind = str(wait_payload.get("semanticKind") or "")
        if decision == "reject":
            return {"semanticKind": semantic_kind, "status": "rejected"}

        if semantic_kind == "choice":
            mention = str(wait_payload.get("mention") or "")
            if custom_definition and custom_definition.strip():
                self._offers.create(
                    session_id=session_id,
                    run_id=run_id,
                    owner_id=principal.actor_user_id,
                    kind="choice",
                    payload={
                        "mention": mention,
                        "customDefinition": custom_definition.strip(),
                    },
                )
                return {
                    "semanticKind": "choice",
                    "status": "custom_definition",
                    "customDefinition": custom_definition.strip(),
                }

            if not choice_id:
                raise ModelError("validation_failed", 422)
            # 实时复核所选候选仍处于当前主体的可见选项集合中，已撤权/漂移报 409
            live_choices = await self.refresh_choice_options(
                principal=principal, wait_payload=wait_payload
            )
            matched = next((c for c in live_choices if c.get("choiceId") == choice_id), None)
            if matched is None:
                raise ModelError("semantic_choice_stale", 409)
            self._offers.create(
                session_id=session_id,
                run_id=run_id,
                owner_id=principal.actor_user_id,
                kind="choice",
                payload={
                    "mention": mention,
                    "choiceId": choice_id,
                    "selectedAssetId": matched["assetId"],
                    "selectedVersionId": matched["versionId"],
                    "selectedName": matched["name"],
                },
            )
            return {
                "semanticKind": "choice",
                "status": "selected",
                "choiceId": choice_id,
                "assetId": matched["assetId"],
                "versionId": matched["versionId"],
                "name": matched["name"],
            }

        if semantic_kind == "semantic_result_choice":
            if not selected_offer_id:
                raise ModelError("validation_failed", 422)
            # 核验被选中的回执仍属于本人且未过期
            self._offers.load(
                UUID(selected_offer_id),
                owner_id=principal.actor_user_id,
                session_id=session_id,
            )
            return {
                "semanticKind": "semantic_result_choice",
                "status": "selected",
                "selectedOfferId": selected_offer_id,
            }

        if semantic_kind == "semantic_draft":
            merged = {**(wait_payload.get("fields") or {}), **(draft_fields or {})}
            code = str(merged.get("code") or "").strip()
            name = str(merged.get("name") or "").strip()
            if not code or not name:
                raise ModelError("validation_failed", 422)
            owner_scope_id = merged.get("ownerScopeId") or wait_payload.get("ownerScopeId")
            usage_scope_id = merged.get("usageScopeId") or wait_payload.get("usageScopeId")
            draft_body: dict[str, Any] = {
                "requestKey": f"chat-draft:{action_id}",
                "code": code,
                "domain": str(merged.get("domain") or "sales"),
                "name": name,
                "summary": str(merged.get("summary") or ""),
                "unit": str(merged.get("unit") or "cny_cent"),
                "definition": {
                    "formula": str(merged.get("formula") or ""),
                    "grain": str(merged.get("grain") or ""),
                    "eventTimeField": str(merged.get("eventTimeField") or ""),
                    "parameterExamples": wait_payload.get("parameterExamples") or {},
                },
                "sourceLocation": f"chat:result:{wait_payload.get('resultRef') or run_id}",
            }
            if owner_scope_id:
                draft_body["ownerScopeId"] = str(owner_scope_id)
            if usage_scope_id:
                draft_body["usageScopeId"] = str(usage_scope_id)
            saved = await self._web.result_draft(principal, draft_body)
            return {"semanticKind": "semantic_draft", "status": "saved", "draft": saved}

        if semantic_kind == "semantic_revision":
            merged = {**(wait_payload.get("proposedFields") or {}), **(draft_fields or {})}
            saved = await self._web.revision_save(
                principal,
                {
                    "requestKey": f"chat-revision:{action_id}",
                    "assetId": str(wait_payload["assetId"]),
                    "expectedContentHash": str(wait_payload["expectedContentHash"]),
                    "proposedFields": merged,
                },
            )
            return {"semanticKind": "semantic_revision", "status": "saved", "draft": saved}

        return {"semanticKind": semantic_kind, "status": "noop"}

    def list_run_suggestions(
        self,
        *,
        principal: TrustedContext,
        run_id: UUID,
    ) -> list[dict[str, Any]]:
        """列出指定 Run 回答下方待勾选的指标保存建议卡（最多 3 项，严格校验本人归属）。"""
        offers = self._offers.list_offers(
            owner_id=principal.actor_user_id,
            run_id=run_id,
            kinds=("draft_offer",),
            statuses=("active", "saved"),
            limit=3,
        )
        return [
            {
                "offerId": str(row.offer_id),
                "status": row.status,
                "reuseReason": str(data.get("reuseReason") or ""),
                "resultRef": data.get("resultRef"),
                "fields": data.get("fields") or {},
                "savedAssetId": data.get("savedAssetId"),
                "savedVersionId": data.get("savedVersionId"),
                "expiresAt": row.expires_at.isoformat(),
            }
            for row, data in offers
        ]

    async def handle_suggestion_action(
        self,
        *,
        principal: TrustedContext,
        run_id: UUID,
        offer_id: UUID,
        action: str,
        fields_override: dict[str, Any] | None = None,
        request_key: str | None = None,
    ) -> dict[str, Any]:
        """响应主动建议卡的保存或暂不保存操作（单卡幂等，重复点击返回同一草稿）。"""
        row, data = self._offers.load(
            offer_id,
            owner_id=principal.actor_user_id,
            kind="draft_offer",
            run_id=run_id,
            allow_statuses=("active", "saved"),
        )
        if action == "dismiss":
            self._offers.update_status(
                row.offer_id, owner_id=principal.actor_user_id, status="dismissed"
            )
            return {"offerId": str(row.offer_id), "status": "dismissed"}

        if row.status == "saved" and data.get("savedAssetId"):
            return {
                "offerId": str(row.offer_id),
                "status": "saved",
                "assetId": data["savedAssetId"],
                "versionId": data.get("savedVersionId"),
            }

        merged = {**(data.get("fields") or {}), **(fields_override or {})}
        name = str(merged.get("name") or "").strip()
        code = str(merged.get("code") or f"personal.metric_{str(row.offer_id)[:8]}").strip()
        if not name:
            raise ModelError("validation_failed", 422)

        owner_scope_id = merged.get("ownerScopeId") or data.get("ownerScopeId")
        usage_scope_id = merged.get("usageScopeId") or data.get("usageScopeId")
        # 采用基于 offer_id 的确定性幂等键，保证断线/重试保存不会重复写入草稿
        offer_body: dict[str, Any] = {
            "requestKey": request_key or f"offer-save:{row.offer_id}",
            "code": code,
            "domain": str(merged.get("domain") or "sales"),
            "name": name,
            "summary": str(merged.get("summary") or ""),
            "unit": str(merged.get("unit") or "cny_cent"),
            "definition": {
                "formula": str(merged.get("formula") or ""),
                "grain": str(merged.get("grain") or ""),
                "eventTimeField": str(merged.get("eventTimeField") or ""),
            },
            "sourceLocation": f"chat:offer:{row.offer_id}",
        }
        if owner_scope_id:
            offer_body["ownerScopeId"] = str(owner_scope_id)
        if usage_scope_id:
            offer_body["usageScopeId"] = str(usage_scope_id)
        saved = await self._web.result_draft(principal, offer_body)
        self._offers.update_status(
            row.offer_id,
            owner_id=principal.actor_user_id,
            status="saved",
            payload_patch={
                "savedAssetId": saved.get("assetId"),
                "savedVersionId": saved.get("versionId"),
            },
        )
        return {
            "offerId": str(row.offer_id),
            "status": "saved",
            "assetId": saved.get("assetId"),
            "versionId": saved.get("versionId"),
        }
