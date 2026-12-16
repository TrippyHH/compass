"""七个正式语义业务工具运行时调度器（4 个运行时工具 + 3 个治理工具）。

职责：
- 统一承接 `search_semantics`、`get_metric_definition`、`resolve_semantics`、`query_metric`、
  `discover_semantic_candidates`、`review_semantic_change`、`submit_semantic_change` 的执行逻辑；
- 将计划 `query_ref`、搜索游标（含 8 轮预算止停）、查询回执与候选提议加密落库至
  `semantic_metric_offer`；
- 遇到多候选歧义（`needs_clarification`）或需要人工确认（建草稿/修订/多结果指认/送审）时，
  返回标准结构化暂停载荷供 Durable Runtime 写入 `AgentWait`，在原轮次挂起等待用户决策。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from compass_agent.context_runtime.contracts import AccessRef
from compass_agent.models.errors import ModelError
from compass_agent.schemas import TrustedContext
from compass_agent.semantic.client import WebSemanticClient
from compass_agent.semantic.execution import MetricOperation, SemanticMetricExecutor
from compass_agent.semantic.offers import SemanticOfferStore


@dataclass(frozen=True, slots=True)
class SemanticToolOutput:
    """语义工具执行统一输出，附带需要合入 Run 血缘的来源引用与可选挂起审批请求。"""

    payload: dict[str, Any]
    access_refs: tuple[AccessRef, ...] = ()
    fact_refs: tuple[str, ...] = ()
    wait_request: dict[str, Any] | None = None


def _signature(obj: dict[str, Any]) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class SemanticToolRuntime:
    """单次 Run 作用域内的语义业务工具执行核心。"""

    def __init__(
        self,
        *,
        web_client: WebSemanticClient,
        offer_store: SemanticOfferStore,
        executor: SemanticMetricExecutor,
    ) -> None:
        self._web = web_client
        self._offers = offer_store
        self._executor = executor

    async def search_semantics(
        self,
        *,
        principal: TrustedContext,
        session_id: UUID,
        run_id: UUID,
        call_id: str,
        args: dict[str, Any],
        pinned_release_ids: list[str] | None = None,
    ) -> SemanticToolOutput:
        """在授权语义目录内分页检索，强制执行单 Run 8 轮预算与同签名止停。"""
        query = str(args.get("query") or "").strip()
        kinds = args.get("kinds") if isinstance(args.get("kinds"), list) else None
        domain = str(args["domain"]) if args.get("domain") else None
        scope_filter = str(args["scope_filter"]) if args.get("scope_filter") else None
        limit = int(args.get("limit") or 12)
        offset = 0

        # 若携带续页游标，先核验游标归属当前 Run 与所有者
        cursor_id = args.get("cursor")
        if cursor_id:
            try:
                _, cursor_data = self._offers.load(
                    UUID(str(cursor_id)),
                    owner_id=principal.actor_user_id,
                    kind="search_cursor",
                    run_id=run_id,
                )
            except (ValueError, ModelError):
                return SemanticToolOutput(
                    payload={
                        "status": "invalid_cursor",
                        "message": "搜索游标无效、已过期或不属于当前运行。",
                    }
                )
            offset = int(cursor_data.get("nextOffset") or 0)
            query = str(cursor_data.get("query") or query)
            kinds = cursor_data.get("kinds")
            domain = cursor_data.get("domain")
            scope_filter = cursor_data.get("scopeFilter")

        sig = _signature(
            {
                "query": query,
                "kinds": kinds,
                "domain": domain,
                "scopeFilter": scope_filter,
                "offset": offset,
                "limit": limit,
            }
        )
        budget_state, cached_page = self._offers.check_and_record_search(
            session_id=session_id,
            run_id=run_id,
            owner_id=principal.actor_user_id,
            call_id=call_id,
            signature=sig,
        )
        if budget_state == "replay" and cached_page is not None:
            refs = _definition_refs(principal, list(cached_page.get("items") or []))
            return SemanticToolOutput(payload=cached_page, access_refs=refs)
        if budget_state == "budget_exhausted":
            return SemanticToolOutput(
                payload={
                    "status": "budget_exhausted",
                    "items": [],
                    "message": (
                        "语义检索重复无新线索或已达到单次运行 8 轮上限，"
                        "请基于已有信息作答或请求澄清。"
                    ),
                }
            )

        data = await self._web.search(
            principal,
            query=query,
            kinds=kinds,
            domain=domain,
            scope_filter=scope_filter,
            offset=offset,
            limit=limit,
            pinned_release_ids=pinned_release_ids,
        )
        next_cursor: str | None = None
        if data.get("nextOffset") is not None:
            next_cursor = str(
                self._offers.create(
                    session_id=session_id,
                    run_id=run_id,
                    owner_id=principal.actor_user_id,
                    kind="search_cursor",
                    payload={
                        "query": query,
                        "kinds": kinds,
                        "domain": domain,
                        "scopeFilter": scope_filter,
                        "nextOffset": data["nextOffset"],
                    },
                )
            )
        page = {
            "status": "ok",
            "total": data.get("total", 0),
            "items": data.get("items", []),
            "cursor": next_cursor,
            "manifestHash": data.get("manifestHash", ""),
        }
        self._offers.check_and_record_search(
            session_id=session_id,
            run_id=run_id,
            owner_id=principal.actor_user_id,
            call_id=call_id,
            signature=sig,
            result_page=page,
        )
        refs = _definition_refs(principal, data.get("items", []))
        return SemanticToolOutput(payload=page, access_refs=refs)

    async def get_metric_definition(
        self,
        *,
        principal: TrustedContext,
        args: dict[str, Any],
        pinned_release_ids: list[str] | None = None,
    ) -> SemanticToolOutput:
        """读取固定清单中可见资产的完整定义、别名与可见关系边。"""
        asset_id = str(args.get("asset_id") or "").strip()
        version_id = str(args["version_id"]) if args.get("version_id") else None
        data = await self._web.definition(
            principal,
            asset_id=asset_id,
            version_id=version_id,
            pinned_release_ids=pinned_release_ids,
        )
        refs = _definition_refs(principal, [data])
        return SemanticToolOutput(payload={"status": "ok", "definition": data}, access_refs=refs)

    async def resolve_semantics(
        self,
        *,
        principal: TrustedContext,
        session_id: UUID,
        run_id: UUID,
        args: dict[str, Any],
        pinned_release_ids: list[str] | None = None,
    ) -> SemanticToolOutput:
        """在完整可见目录解析指标称谓与参数；唯一绑定时签发加密 query_ref，多候选触发澄清。"""
        mention = str(args.get("mention") or "").strip()
        metric_id = str(args["metric_id"]) if args.get("metric_id") else None
        dimensions = args.get("dimensions") if isinstance(args.get("dimensions"), list) else None
        parameters = args.get("parameters") if isinstance(args.get("parameters"), dict) else None
        historical_as_of = str(args["historical_as_of"]) if args.get("historical_as_of") else None

        # 先检查本 Run 是否已有用户对同一称谓确认过的口径选择或自填算法
        prior_choices = self._offers.list_offers(
            owner_id=principal.actor_user_id,
            run_id=run_id,
            kinds=("choice",),
            statuses=("active", "consumed"),
            limit=10,
        )
        confirmed_by_choice = False
        if not metric_id:
            for _row, ch in prior_choices:
                if ch.get("mention") == mention:
                    if ch.get("customDefinition"):
                        return SemanticToolOutput(
                            payload={
                                "status": "user_definition",
                                "mention": mention,
                                "customDefinition": ch["customDefinition"],
                                "message": (
                                    "已采用用户在本轮补充的计算口径，可在授权明细上试算并注明方法。"
                                ),
                            }
                        )
                    if ch.get("selectedAssetId"):
                        metric_id = str(ch["selectedAssetId"])
                        confirmed_by_choice = True
                        break

        res = await self._web.resolve(
            principal,
            mention=mention,
            metric_id=metric_id,
            dimensions=dimensions,
            parameters=parameters,
            historical_as_of=historical_as_of,
            pinned_release_ids=pinned_release_ids,
        )
        status = str(res.get("status") or "no_match")

        if status == "resolved":
            plan_id = self._offers.create(
                session_id=session_id,
                run_id=run_id,
                owner_id=principal.actor_user_id,
                kind="query_plan",
                payload=res,
            )
            refs = _definition_refs(principal, [res["metric"]])
            resolved_payload: dict[str, Any] = {
                "status": "resolved",
                "queryRef": str(plan_id),
                "metric": res["metric"],
                "resolvedParameters": res["resolvedParameters"],
                "previousEqualWindow": res.get("previousEqualWindow"),
                "manifestHash": res.get("manifestHash", ""),
            }
            if confirmed_by_choice:
                # 明确告知模型用户已在本轮口径选择卡中完成确认，避免重复反问并直接进入 query_metric
                resolved_payload["confirmedByUserChoice"] = True
                resolved_payload["userChoiceNote"] = (
                    "用户已在本轮口径选择卡中确认选用该口径，"
                    "请直接使用 queryRef 调用 query_metric 完成取数。"
                )
            return SemanticToolOutput(
                payload=resolved_payload,
                access_refs=refs,
            )

        if status == "needs_clarification":
            choices = list(res.get("choices") or [])[:3]
            refs = _definition_refs(principal, choices)
            wait_request = {
                "semanticKind": "choice",
                "mention": mention,
                "prompt": res.get("prompt") or f"找到多个「{mention}」口径，请选择本次查询的口径。",
                "choices": choices,
                "allowCustomDefinition": True,
                "pinnedReleaseIds": pinned_release_ids or [],
                "manifestHash": res.get("manifestHash", ""),
            }
            return SemanticToolOutput(
                payload={
                    "status": "needs_clarification",
                    "mention": mention,
                    "prompt": wait_request["prompt"],
                    "choices": choices,
                },
                access_refs=refs,
                wait_request=wait_request,
            )

        # no_match / unavailable_binding / query_forbidden / needs_parameters
        metric_item = res.get("metric")
        refs = _definition_refs(principal, [metric_item]) if isinstance(metric_item, dict) else ()
        return SemanticToolOutput(payload=res, access_refs=refs)

    async def query_metric(
        self,
        *,
        principal: TrustedContext,
        session_id: UUID,
        run_id: UUID,
        args: dict[str, Any],
        effective_cutoff: datetime | None = None,
        pinned_release_ids: list[str] | None = None,
    ) -> SemanticToolOutput:
        """按本 Run 签发的 query_ref 执行正式指标查询、对比或下钻，返回受控结构化回执。"""
        raw_ref = str(args.get("query_ref") or "").strip()
        try:
            plan_uuid = UUID(raw_ref)
        except ValueError as exc:
            raise ModelError("semantic_offer_not_found", 404) from exc

        _, plan = self._offers.load(
            plan_uuid,
            owner_id=principal.actor_user_id,
            kind="query_plan",
            run_id=run_id,
        )
        op_raw = str(args.get("operation") or "query")
        op: MetricOperation = (
            op_raw if op_raw in {"query", "compare", "drilldown"} else "query"  # type: ignore[assignment]
        )
        comparison = args.get("comparison") if isinstance(args.get("comparison"), dict) else None
        drilldown_group = None
        raw_params = args.get("parameters")
        params_arg: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
        if params_arg.get("group_by"):
            drilldown_group = str(params_arg["group_by"])
        parent_group = (
            args.get("parent_group") if isinstance(args.get("parent_group"), dict) else None
        )

        receipt = await self._executor.execute_plan(
            principal=principal,
            run_id=run_id,
            plan=plan,
            operation=op,
            comparison=comparison,
            drilldown_group=drilldown_group,
            parent_group=parent_group,
            effective_cutoff=effective_cutoff or datetime.now(UTC),
            pinned_release_ids=pinned_release_ids,
        )
        public_dict = receipt.to_public_dict()
        # 加密留存正式查询回执供看板/报告/后续步骤可信引用
        self._offers.create(
            session_id=session_id,
            run_id=run_id,
            owner_id=principal.actor_user_id,
            kind="formal_result",
            offer_id=UUID(receipt.result_id),
            payload={
                "receipt": public_dict,
                "accessRefs": [r.to_dict() for r in receipt.access_refs],
            },
        )
        return SemanticToolOutput(
            payload={"status": "ok", **public_dict},
            access_refs=receipt.access_refs,
            fact_refs=(receipt.result_id,),
        )

    async def discover_semantic_candidates(
        self,
        *,
        principal: TrustedContext,
        session_id: UUID,
        run_id: UUID,
        args: dict[str, Any],
    ) -> SemanticToolOutput:
        """处理开放查询主动建议保存（suggest）、跨轮显式建草稿（requested）与修订原指标（revise_metric）。"""
        trigger = str(args.get("trigger") or "suggest")
        raw_fields = args.get("fields")
        fields: dict[str, Any] = raw_fields if isinstance(raw_fields, dict) else {}
        revise_metric = str(args.get("revise_metric") or "").strip()

        # 路径 A：修订已有可维护指标
        if revise_metric:
            lookup = await self._web.revision_lookup(principal, revise_metric)
            matches = list(lookup.get("items") or [])
            if not matches:
                return SemanticToolOutput(
                    payload={
                        "status": "not_found",
                        "message": f"未找到您有权维护的指标「{revise_metric}」。",
                    }
                )
            if len(matches) > 1:
                return SemanticToolOutput(
                    payload={
                        "status": "needs_selection",
                        "message": "找到多个可修订指标，请明确指定要修订哪一项。",
                        "candidates": matches,
                    }
                )
            target = matches[0]
            preview = await self._web.revision_preview(principal, target["assetId"], fields)
            if not preview.get("hasChanges"):
                return SemanticToolOutput(
                    payload={
                        "status": "no_changes",
                        "message": "所提议字段与现行版本一致，无需创建新修订。",
                    }
                )
            wait_request = {
                "semanticKind": "semantic_revision",
                "assetId": target["assetId"],
                "code": target["code"],
                "name": target["name"],
                "expectedContentHash": preview["contentHash"],
                "diffs": preview["diffs"],
                "proposedFields": fields,
            }
            return SemanticToolOutput(
                payload={"status": "needs_confirmation", "preview": preview},
                wait_request=wait_request,
            )

        # 路径 B：主动建议保存（最多 3 项，自动比对已有等价定义，避免重复打扰）
        if trigger == "suggest":
            existing_offers = self._offers.list_offers(
                owner_id=principal.actor_user_id,
                run_id=run_id,
                kinds=("draft_offer",),
                statuses=("active", "saved", "dismissed"),
                limit=10,
            )
            if len(existing_offers) >= 3:
                return SemanticToolOutput(
                    payload={
                        "status": "limit_reached",
                        "message": "本轮最多提名 3 项可复用指标建议。",
                    }
                )
            name = str(fields.get("name") or "").strip()
            if not name:
                return SemanticToolOutput(
                    payload={"status": "invalid", "message": "提名指标建议须包含业务名称。"}
                )
            check = await self._web.draft_check(
                principal,
                name=name,
                code=str(fields["code"]) if fields.get("code") else None,
                formula=str(fields["formula"]) if fields.get("formula") else None,
            )
            if check.get("hasEquivalent"):
                return SemanticToolOutput(
                    payload={
                        "status": "equivalent_exists",
                        "equivalents": check.get("equivalents", []),
                        "message": "目录中已存在等价或同名指标，不重复提名保存建议。",
                    }
                )
            offer_id = self._offers.create(
                session_id=session_id,
                run_id=run_id,
                owner_id=principal.actor_user_id,
                kind="draft_offer",
                payload={
                    "resultRef": args.get("result_ref"),
                    "reuseReason": str(args.get("reuse_reason") or ""),
                    "fields": fields,
                    "ownerScopeId": args.get("owner_scope_id"),
                    "usageScopeId": args.get("usage_scope_id"),
                },
            )
            return SemanticToolOutput(
                payload={
                    "status": "suggested",
                    "offerId": str(offer_id),
                    "fields": fields,
                    "reuseReason": str(args.get("reuse_reason") or ""),
                }
            )

        # 路径 C：用户在会话中明确要求保存开放查询结果（定位同会话未过期回执）
        result_ref = str(args.get("result_ref") or "").strip()
        open_results = self._offers.list_offers(
            owner_id=principal.actor_user_id,
            session_id=session_id,
            kinds=("open_result", "formal_result"),
            statuses=("active",),
            limit=10,
        )
        if not result_ref:
            if not open_results:
                return SemanticToolOutput(
                    payload={
                        "status": "no_result",
                        "message": (
                            "当前会话没有可引用的未过期查询回执，请重新查询或直接补充定义字段。"
                        ),
                    }
                )
            if len(open_results) > 1:
                options = [
                    {
                        "offerId": str(row.offer_id),
                        "title": str(data.get("title") or data.get("question") or "查询结果"),
                        "createdAt": row.created_at.isoformat(),
                        "summary": str(data.get("summary") or "")[:160],
                    }
                    for row, data in open_results[:5]
                ]
                return SemanticToolOutput(
                    payload={"status": "needs_result_choice", "options": options},
                    wait_request={
                        "semanticKind": "semantic_result_choice",
                        "prompt": "你想保存哪一次计算？请选择要提取的结果。",
                        "options": options,
                        "proposedFields": fields,
                    },
                )
            result_ref = str(open_results[0][0].offer_id)

        try:
            ref_row, ref_data = self._offers.load(
                UUID(result_ref),
                owner_id=principal.actor_user_id,
                session_id=session_id,
            )
        except (ValueError, ModelError) as exc:
            code = exc.code if isinstance(exc, ModelError) else "semantic_offer_not_found"
            return SemanticToolOutput(
                payload={
                    "status": "expired_or_denied",
                    "code": code,
                    "message": "所选查询结果已过期或无权读取，请重新查询后再保存为指标。",
                }
            )

        draft_preview = {
            "semanticKind": "semantic_draft",
            "resultRef": str(ref_row.offer_id),
            "sourceSummary": str(ref_data.get("summary") or "")[:200],
            "parameterExamples": ref_data.get("parameterExamples") or {},
            "fields": {
                "name": fields.get("name") or ref_data.get("title") or "",
                "code": fields.get("code") or "",
                "domain": fields.get("domain") or "sales",
                "unit": fields.get("unit") or "cny_cent",
                "summary": fields.get("summary") or "",
                "formula": fields.get("formula") or "",
                "grain": fields.get("grain") or "",
                "eventTimeField": fields.get("eventTimeField") or "",
            },
            "ownerScopeId": args.get("owner_scope_id"),
            "usageScopeId": args.get("usage_scope_id"),
        }
        return SemanticToolOutput(
            payload={"status": "needs_confirmation", "preview": draft_preview},
            wait_request=draft_preview,
        )

    async def review_semantic_change(
        self,
        *,
        principal: TrustedContext,
        args: dict[str, Any],
    ) -> SemanticToolOutput:
        """治理工具：审查指定草稿版本的校验发现与反向依赖影响范围。"""
        version_id = str(args.get("version_id") or "").strip()
        data = await self._web.review_change(principal, version_id)
        return SemanticToolOutput(payload={"status": "ok", "review": data})

    async def submit_semantic_change(
        self,
        *,
        principal: TrustedContext,
        args: dict[str, Any],
    ) -> SemanticToolOutput:
        """治理工具：在获授权维护者明确请求时提交指定草稿进入两级人工审批。"""
        payload = {
            "versionId": str(args.get("version_id") or ""),
            "expectedDigest": str(args.get("expected_digest") or ""),
            "note": str(args.get("note") or ""),
            "requestKey": str(args.get("request_key") or ""),
            "bindingId": str(args["binding_id"]) if args.get("binding_id") else None,
        }
        data = await self._web.submit_change(principal, payload)
        return SemanticToolOutput(payload={"status": "submitted", "result": data})


def _definition_refs(
    principal: TrustedContext, items: list[dict[str, Any]]
) -> tuple[AccessRef, ...]:
    """为可见语义资产生成待读时复核的 semantic_definition AccessRef 列表。"""
    if principal.scope.kind != "tenant":
        return ()
    refs: list[AccessRef] = []
    seen: set[str] = set()
    for item in items:
        aid = item.get("assetId")
        vid = item.get("versionId")
        if not aid:
            continue
        key = f"{aid}:{vid or ''}"
        if key in seen:
            continue
        seen.add(key)
        refs.append(
            AccessRef(
                tenant_id=str(principal.scope.tenant_id),
                workspace_id=str(principal.scope.workspace_id),
                binding=key,
                revision=str(item.get("versionNo") or "1"),
                kind="semantic_definition",
            )
        )
    return tuple(refs)
