"""Classroom hybrid workflows: dynamic JS, fixed proposal and weekly Skill."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID, uuid5

from compass_agent.runtime import retail
from compass_agent.schemas import (
    ExecutionWorkflowView,
    ProposalPeriod,
    RunExecutionNode,
    RunProposalView,
    TrustedContext,
    WorkflowAssetView,
    WorkflowSaveOfferView,
    WorkflowUseView,
)

from . import profiles
from .assets import WorkflowAssets
from .drafts import WorkflowDrafts
from .script import WorkflowScriptError, execute_script
from .weekly import build_weekly_review

CHANNEL_ATTRIBUTION = "channel_attribution@1"
CHANNEL_OVERVIEW = "channel_overview@1"
CONTRACTS = {CHANNEL_ATTRIBUTION, CHANNEL_OVERVIEW}
BUDGET_ADJUSTMENT_CENT = -5000
BUDGET_MAX_CENT = 10000
BUDGET_DECLINE_CENT = 10000

Emit = Callable[[Any], Awaitable[None]]

CHANNEL_ATTRIBUTION_SOURCE = """const lead = await agent("channel_compare", args);
if (lead.status !== "ok") {
  return { status: "needs_data", evidenceRefs: lead.evidenceRefs || [] };
}
const direction = (lead.deltaCent || 0) < 0 ? "down" : "up";
const input = { channelCode: lead.channelCode, direction };
const [products, review] = await parallel([
  () => agent("product_breakdown", input),
  () => agent("scope_review", input),
]);
if (products.status !== "ok" || review.status !== "ok") {
  return { status: "needs_review", evidenceRefs: [lead.evidenceRef] };
}
return {
  status: "ok",
  evidenceRefs: [lead.evidenceRef, products.evidenceRef, review.evidenceRef],
};
"""

CHANNEL_OVERVIEW_SOURCE = """const lead = await agent("channel_overview", args);
return { status: lead.status || "needs_data", evidenceRefs: lead.evidenceRefs || [] };
"""


class WorkflowFlowError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or "流程未能完成。"
        super().__init__(code)


@dataclass(slots=True)
class WorkflowOutcome:
    status: Literal["ok", "needs_data", "needs_review"]
    report: str
    workflow: WorkflowUseView
    args: dict
    entry_contract: str
    source: str
    draft: WorkflowSaveOfferView | None = None
    proposal: RunProposalView | None = None
    wait_id: UUID | None = None


def _now_ms() -> int:
    return int(time.time() * 1000)


class HybridWorkflows:
    def __init__(
        self,
        *,
        assets: WorkflowAssets | None = None,
        drafts: WorkflowDrafts | None = None,
        retail_service: retail.RetailService,
    ) -> None:
        self.assets = assets
        self.drafts = drafts or WorkflowDrafts()
        self.retail = retail_service

    # -- dynamic JS ------------------------------------------------------

    async def run_dynamic(
        self,
        context: TrustedContext,
        control,
        periods: profiles.Periods,
        *,
        asset: WorkflowAssetView | None = None,
        source: str | None = None,
        contract: str | None = None,
        emit: Emit | None = None,
    ) -> WorkflowOutcome:
        binding = self.retail.binding_for(context)
        if binding is None:
            raise WorkflowFlowError("retail_unavailable", "当前工作区没有可用的零售只读连接。")
        if asset is not None:
            source = asset.script_source
            contract = asset.entry_contract
            mode: Literal["generated", "reused"] = "reused"
            name = asset.name
            version = asset.definition_version
            asset_id = asset.asset_id
        else:
            source = source or CHANNEL_ATTRIBUTION_SOURCE
            contract = contract or CHANNEL_ATTRIBUTION
            mode = "generated"
            name = "渠道异动诊断"
            version = 1
            asset_id = None
        if contract not in CONTRACTS:
            raise WorkflowFlowError("invalid_contract", "不支持的入口契约。")
        workflow = WorkflowUseView(
            mode=mode,
            asset_id=asset_id,
            name=name,
            definition_version=version,
            entry_contract=contract,
        )
        run_context = profiles.WorkflowContext(
            retail_service=self.retail, binding=binding, periods=periods
        )
        root_id = f"wf_{uuid5(control.id, 'workflow').hex[:10]}"
        await self._node(
            emit,
            id=root_id,
            revision=1,
            kind="workflow",
            status="running",
            title=name,
            summary="正在执行工作流脚本",
            workflow=workflow,
        )
        counter = {"value": 0}

        async def dispatch(profile: str, value: dict) -> dict:
            counter["value"] += 1
            child_id = f"{root_id}_s{counter['value']}"
            label = {
                "channel_compare": "渠道分析",
                "channel_overview": "渠道概览",
                "product_breakdown": "商品贡献",
                "scope_review": "口径复核",
            }.get(profile, profile)
            await self._node(
                emit,
                id=child_id,
                parent_id=root_id,
                revision=1,
                kind="subagent",
                status="running",
                title=label,
                summary="独立查询当前授权数据",
            )
            try:
                result = await profiles.run_profile(run_context, profile, value)
            except (WorkflowScriptError, retail.RetailToolError) as exc:
                await self._node(
                    emit,
                    id=child_id,
                    parent_id=root_id,
                    revision=2,
                    kind="subagent",
                    status="failed",
                    title=label,
                    summary=getattr(exc, "code", "child_failed"),
                )
                raise
            await self._node(
                emit,
                id=child_id,
                parent_id=root_id,
                revision=2,
                kind="subagent",
                status="completed" if result.get("status") == "ok" else "failed",
                title=label,
                summary="已完成独立核验"
                if result.get("status") == "ok"
                else str(result.get("message") or result.get("status")),
            )
            return result

        try:
            value = await execute_script(
                source,
                periods.as_dict(),
                dispatch,
                timeout=min(60.0, max(5.0, control.remaining_seconds())),
            )
        except WorkflowScriptError as exc:
            await self._node(
                emit,
                id=root_id,
                revision=2,
                kind="workflow",
                status="failed",
                title=name,
                summary=exc.code,
                workflow=workflow,
            )
            message = {
                "runner_unavailable": (
                    "工作流运行器不可用：请确认 Agent 运行环境已安装 Node 24，"
                    "或设置 COMPASS_NODE_BINARY。"
                ),
                "runner_exited": "工作流运行器异常退出，请检查 Node 版本与运行日志。",
                "script_timeout": "工作流脚本执行超过时限。",
                "invalid_script": "工作流脚本语法无效。",
            }.get(exc.code, f"工作流脚本未能完成（{exc.code}）。")
            raise WorkflowFlowError(exc.code, message) from exc
        status, report, evidence = self._verify(contract, value, run_context)
        await self._node(
            emit,
            id=root_id,
            revision=2,
            kind="workflow",
            status="completed" if status == "ok" else "failed",
            title=name,
            summary="脚本执行与核验完成" if status == "ok" else "脚本结果未通过核验",
            workflow=workflow,
        )
        draft = None
        if mode == "generated" and status == "ok" and self.drafts is not None:
            draft = self.drafts.offer(
                context,
                name=name,
                entry_contract=contract,
                script_source=source,
                args=periods.as_dict(),
                summary=report[:2000],
            )
        outcome = WorkflowOutcome(
            status=status,
            report=report,
            workflow=workflow,
            args=periods.as_dict(),
            entry_contract=contract,
            source=source,
        )
        if draft is not None:
            outcome.draft = WorkflowSaveOfferView(
                draft_id=draft.draft_id, name=draft.name, entry_contract=draft.entry_contract
            )
        return outcome

    def _verify(
        self, contract: str, value: object, run_context: profiles.WorkflowContext
    ) -> tuple[Literal["ok", "needs_data", "needs_review"], str, list[str]]:
        if not isinstance(value, dict):
            return "needs_review", "脚本没有返回结构化结果。", []
        refs = value.get("evidenceRefs")
        refs = [ref for ref in refs if isinstance(ref, str)] if isinstance(refs, list) else []
        evidence = [run_context.evidence[ref] for ref in refs if ref in run_context.evidence]
        required = (
            {"channel_compare", "product_breakdown", "scope_review"}
            if contract == CHANNEL_ATTRIBUTION
            else {"channel_overview"}
        )
        profiles_present = {item.profile for item in evidence}
        if value.get("status") != "ok" or not required <= profiles_present:
            return (
                "needs_review",
                "脚本结果未包含入口契约要求的全部证据，未提交为可保存工作流。",
                refs,
            )
        return "ok", self._report(evidence), refs

    # -- fixed proposal --------------------------------------------------

    async def run_budget(
        self,
        context: TrustedContext,
        control,
        periods: profiles.Periods,
        *,
        emit: Emit | None = None,
    ) -> WorkflowOutcome:
        binding = self.retail.binding_for(context)
        if binding is None:
            raise WorkflowFlowError("retail_unavailable", "当前工作区没有可用的零售只读连接。")
        run_context = profiles.WorkflowContext(
            retail_service=self.retail, binding=binding, periods=periods
        )
        root_id = f"wf_{uuid5(control.id, 'budget').hex[:10]}"
        await self._node(
            emit,
            id=root_id,
            revision=1,
            kind="workflow",
            status="running",
            title="广告预算调整提案",
            summary="权限与活动预检通过，准备对比时段与证据",
            workflow=WorkflowUseView(mode="fixed", name="budget_proposal@1"),
        )
        result = await run_context.query("channel", None)
        if result.status != "ok" or not result.rows:
            await self._node(
                emit,
                id=root_id,
                revision=2,
                kind="workflow",
                status="failed",
                title="广告预算调整提案",
                summary="没有可用的渠道证据",
            )
            raise WorkflowFlowError("budget_evidence_missing", "没有可用的渠道证据。")
        lead = min(result.rows, key=lambda row: row.delta_cent or 0)
        delta = lead.delta_cent or 0
        await self._node(
            emit,
            id=f"{root_id}_channel",
            parent_id=root_id,
            revision=2,
            kind="subagent",
            status="completed",
            title="渠道分析",
            summary=f"{lead.code} 较基准段 {delta / 100:,.2f} 元",
        )
        if delta > -BUDGET_DECLINE_CENT:
            await self._node(
                emit,
                id=root_id,
                revision=2,
                kind="workflow",
                status="completed",
                title="广告预算调整提案",
                summary="下滑未达到课堂阈值，不生成提案",
            )
            return WorkflowOutcome(
                status="needs_data",
                report="渠道下滑未达到课堂阈值，未生成预算提案。",
                workflow=WorkflowUseView(mode="fixed", name="budget_proposal@1"),
                args=periods.as_dict(),
                entry_contract="budget_proposal@1",
                source="",
            )
        wait_id = uuid5(control.id, "budget_proposal@1:budget_decision")
        proposal = RunProposalView(
            proposal_id=uuid5(control.id, "budget_proposal@1:proposal"),
            revision=1,
            title="课堂演示活动广告预算调整",
            activity="课堂演示活动",
            adjustment_cent=BUDGET_ADJUSTMENT_CENT,
            max_adjustment_cent=BUDGET_MAX_CENT,
            baseline=ProposalPeriod(
                start=periods.baseline_start.isoformat(),
                end=periods.baseline_end.isoformat(),
            ),
            current=ProposalPeriod(
                start=periods.current_start.isoformat(),
                end=periods.current_end.isoformat(),
            ),
            channel_code=lead.code,
            evidence_summary=(
                f"{lead.name}({lead.code}) 实付较基准段变化 {delta / 100:,.2f} 元；"
                "提案仅进入待审，不写入实际预算。"
            ),
        )
        await self._node(
            emit,
            id=root_id,
            revision=2,
            kind="workflow",
            status="waiting",
            title="广告预算调整提案",
            summary="等待人工决策",
        )
        return WorkflowOutcome(
            status="ok",
            report=proposal.evidence_summary,
            workflow=WorkflowUseView(mode="fixed", name="budget_proposal@1"),
            args=periods.as_dict(),
            entry_contract="budget_proposal@1",
            source="",
            proposal=proposal,
            wait_id=wait_id,
        )

    # -- weekly Skill ----------------------------------------------------

    async def run_weekly(
        self,
        context: TrustedContext,
        control,
        periods: profiles.Periods,
        *,
        emit: Emit | None = None,
    ) -> WorkflowOutcome:
        binding = self.retail.binding_for(context)
        if binding is None:
            raise WorkflowFlowError("retail_unavailable", "当前工作区没有可用的零售只读连接。")
        run_context = profiles.WorkflowContext(
            retail_service=self.retail, binding=binding, periods=periods
        )
        root_id = f"wf_{uuid5(control.id, 'weekly').hex[:10]}"
        await self._node(
            emit,
            id=root_id,
            revision=1,
            kind="skill",
            status="running",
            title="每周经营复盘",
            summary="已加载 SKILL.md，准备两段单期渠道数据",
        )
        windows = []
        for _label, period in (
            ("baseline", (periods.baseline_start, periods.baseline_end)),
            ("current", (periods.current_start, periods.current_end)),
        ):
            result = await run_context.query_single("channel", period)
            covered = result.status == "ok" and bool(result.rows)
            windows.append(
                {
                    "start": period[0].isoformat(),
                    "end": period[1].isoformat(),
                    "covered": covered,
                    "rows": {row.code: row.paid_cent for row in result.rows},
                    "names": {row.code: row.name for row in result.rows},
                }
            )
        report = build_weekly_review(windows[0], windows[1])
        status: Literal["ok", "needs_data"] = "ok" if report.get("status") == "ok" else "needs_data"
        markdown = self._weekly_report(report, windows)
        await self._node(
            emit,
            id=root_id,
            revision=2,
            kind="skill",
            status="completed" if status == "ok" else "empty",
            title="每周经营复盘",
            summary="周报已生成" if status == "ok" else "数据缺口，周报未完成",
        )
        return WorkflowOutcome(
            status=status,
            report=markdown,
            workflow=WorkflowUseView(mode="fixed", name="weekly_retail_review@1"),
            args=periods.as_dict(),
            entry_contract="weekly_retail_review@1",
            source="",
        )

    # -- helpers ---------------------------------------------------------

    def find_asset(
        self, context: TrustedContext, contract: str = CHANNEL_ATTRIBUTION
    ) -> WorkflowAssetView | None:
        if self.assets is None:
            return None
        try:
            page = self.assets.list(context, active_only=True, limit=20)
        except Exception:
            return None
        return next((item for item in page.items if item.entry_contract == contract), None)

    def _report(self, evidence: list[profiles.Evidence]) -> str:
        channel = next((item for item in evidence if item.profile == "channel_compare"), None)
        products = next((item for item in evidence if item.profile == "product_breakdown"), None)
        review = next((item for item in evidence if item.profile == "scope_review"), None)
        lines = ["## 渠道异动诊断"]
        if channel is not None and channel.result.rows:
            lead = max(channel.result.rows, key=lambda row: abs(row.delta_cent or 0))
            delta = (lead.delta_cent or 0) / 100
            lines.append(
                f"- 变化最大的渠道：{lead.name}（{lead.code}），"
                f"实付 {lead.paid_cent / 100:,.2f} 元，较基准段 {delta:,.2f} 元。"
            )
        if products is not None and products.result.rows:
            lines.append("### 商品贡献")
            for row in products.result.rows[:3]:
                lines.append(
                    f"- {row.name}（{row.code}）：实付 {row.paid_cent / 100:,.2f} 元，"
                    f"变化 {((row.delta_cent or 0) / 100):,.2f} 元。"
                )
        if review is not None:
            lines.append("### 口径复核")
            lines.append("- 已独立复核日期、渠道与变化方向，结果通过。")
        return "\n".join(lines)

    def _weekly_report(self, report: dict, windows: list[dict]) -> str:
        lines = ["## 本周概览"]
        if report.get("totals"):
            baseline = report["totals"][0]
            current = report["totals"][-1]
            lines.append(
                f"- 基准段实付 {baseline['paidCent'] / 100:,.2f} 元，"
                f"本周 {current['paidCent'] / 100:,.2f} 元。"
            )
        if report.get("status") != "ok":
            missing = [f"{item['start']} 至 {item['end']}" for item in report.get("missing", [])]
            lines.append(f"- 数据缺口：{'、'.join(missing) or '部分周期无数据'}；周报未完成。")
        lines.append("## 渠道变化")
        for item in report.get("channels", [])[:5]:
            lines.append(
                f"- {item['code']}：{item['baselineCent'] / 100:,.2f} → "
                f"{item['currentCent'] / 100:,.2f} 元，变化 {item['deltaCent'] / 100:,.2f} 元。"
            )
        lines.append("## 下周跟踪")
        for item in report.get("tracking", []):
            lines.append(f"- 继续跟踪 {item['code']} 的实付变化。")
        return "\n".join(lines)

    async def _node(
        self,
        emit: Emit | None,
        *,
        id: str,
        revision: int,
        kind: Literal["model", "narration", "tool", "workflow", "skill", "subagent", "group"],
        status: Literal[
            "preparing",
            "running",
            "completed",
            "empty",
            "failed",
            "canceled",
            "waiting",
            "incomplete",
        ],
        title: str,
        summary: str = "",
        parent_id: str | None = None,
        workflow: WorkflowUseView | None = None,
    ) -> None:
        if emit is None:
            return
        now = _now_ms()
        workflow_view = (
            ExecutionWorkflowView(
                mode=workflow.mode,
                asset_id=workflow.asset_id,
                name=workflow.name,
                definition_version=workflow.definition_version,
            )
            if workflow is not None
            else None
        )
        await emit(
            RunExecutionNode(
                id=id,
                parent_id=parent_id,
                revision=revision,
                kind=kind,
                status=status,
                title=title,
                summary=summary,
                started_at_ms=now,
                ended_at_ms=now if status != "running" else None,
                workflow=workflow_view,
            )
        )


__all__ = [
    "BUDGET_ADJUSTMENT_CENT",
    "BUDGET_DECLINE_CENT",
    "BUDGET_MAX_CENT",
    "CHANNEL_ATTRIBUTION",
    "CHANNEL_ATTRIBUTION_SOURCE",
    "CHANNEL_OVERVIEW",
    "CHANNEL_OVERVIEW_SOURCE",
    "CONTRACTS",
    "HybridWorkflows",
    "WorkflowFlowError",
    "WorkflowOutcome",
]
