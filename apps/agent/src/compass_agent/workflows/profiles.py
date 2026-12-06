"""Fixed read-only SubAgent profiles for generated workflows.

The MVP keeps the profile boundary deterministic: each profile runs against the
current workspace Retail binding, verifies its own result and returns only a
bounded business object to the JS script. Model-driven SubAgents remain a later
extension; the contract and isolation are already explicit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Literal
from uuid import uuid4

from compass_agent.runtime import retail

from .script import WorkflowScriptError

PROFILES = {"channel_compare", "product_breakdown", "scope_review", "channel_overview"}
DEFAULT_BASELINE = (date(2025, 11, 17), date(2025, 11, 24))
DEFAULT_CURRENT = (date(2025, 11, 24), date(2025, 12, 1))
_DATE = re.compile(r"20\d{2}-\d{2}-\d{2}")


@dataclass(frozen=True, slots=True)
class Periods:
    baseline_start: date
    baseline_end: date
    current_start: date
    current_end: date

    def as_dict(self) -> dict:
        return {
            "baseline": {
                "start": self.baseline_start.isoformat(),
                "end": self.baseline_end.isoformat(),
            },
            "current": {
                "start": self.current_start.isoformat(),
                "end": self.current_end.isoformat(),
            },
        }


@dataclass(frozen=True, slots=True)
class Evidence:
    ref: str
    profile: str
    channel_code: str | None
    period: tuple[date, date]
    result: retail.RetailQueryResult


@dataclass(slots=True)
class WorkflowContext:
    retail_service: retail.RetailService
    binding: retail.RetailBinding
    periods: Periods
    evidence: dict[str, Evidence] = field(default_factory=dict)
    _counter: int = 0

    async def query(
        self, dimension: Literal["channel", "product"], channel_code: str | None
    ) -> retail.RetailQueryResult:
        return await self.query_range(
            dimension,
            retail.DateRange(self.periods.baseline_start, self.periods.baseline_end),
            retail.DateRange(self.periods.current_start, self.periods.current_end),
            channel_code,
        )

    async def query_single(
        self, dimension: Literal["channel"], period: tuple[date, date]
    ) -> retail.RetailQueryResult:
        return await self.query_range(dimension, retail.DateRange(period[0], period[1]), None, None)

    async def query_range(
        self,
        dimension: Literal["channel", "product"],
        period: retail.DateRange,
        compare: retail.DateRange | None,
        channel_code: str | None,
    ) -> retail.RetailQueryResult:
        params = retail.RetailParams(
            dimension=dimension,
            period=period,
            compare=compare,
            channel_code=channel_code,
        )
        prepared = retail.PreparedRetailCall(
            tool_call_id=f"workflow-{uuid4().hex[:8]}", params=params, binding=self.binding
        )
        return await self.retail_service.query(prepared)

    def record(
        self, profile: str, result: retail.RetailQueryResult, channel_code: str | None
    ) -> str:
        self._counter += 1
        ref = f"ev{self._counter}"
        self.evidence[ref] = Evidence(
            ref=ref,
            profile=profile,
            channel_code=channel_code,
            period=(result.period.start, result.period.end),
            result=result,
        )
        return ref


async def run_profile(
    context: WorkflowContext, profile: str, value: dict[str, Any]
) -> dict[str, Any]:
    if profile not in PROFILES:
        raise WorkflowScriptError("invalid_workflow_child")
    if profile == "channel_compare":
        return await _channel(context, profile)
    if profile == "channel_overview":
        return await _channel(context, profile)
    if profile == "product_breakdown":
        channel = value.get("channelCode")
        if not isinstance(channel, str) or not re.match(r"^[A-Z0-9_]{1,24}$", channel):
            raise WorkflowScriptError("invalid_workflow_child")
        return await _products(context, profile, channel)
    return await _review(context, profile, value.get("channelCode"), value.get("direction"))


async def _channel(context: WorkflowContext, profile: str) -> dict[str, Any]:
    result = await context.query("channel", None)
    if result.status not in {"ok", "empty"}:
        return {"status": "needs_data", "evidenceRefs": [], "message": result.error_code}
    ref = context.record(profile, result, None)
    if result.status == "empty" or not result.rows:
        return {"status": "needs_data", "evidenceRefs": [ref]}
    lead = max(result.rows, key=lambda row: abs(row.delta_cent or 0))
    return {
        "status": "ok",
        "evidenceRef": ref,
        "evidenceRefs": [ref],
        "channelCode": lead.code,
        "channelName": lead.name,
        "deltaCent": lead.delta_cent,
        "totalPaidCent": result.total_paid_cent,
        "comparePaidCent": result.total_compare_paid_cent,
        "periods": context.periods.as_dict(),
    }


async def _products(context: WorkflowContext, profile: str, channel: str) -> dict[str, Any]:
    result = await context.query("product", channel)
    if result.status not in {"ok", "empty"}:
        return {"status": "needs_data", "evidenceRefs": [], "message": result.error_code}
    ref = context.record(profile, result, channel)
    if result.status == "empty" or not result.rows:
        return {"status": "needs_data", "evidenceRefs": [ref]}
    top = [
        {
            "code": row.code,
            "name": row.name,
            "paidCent": row.paid_cent,
            "deltaCent": row.delta_cent,
        }
        for row in result.rows[:3]
    ]
    return {
        "status": "ok",
        "evidenceRef": ref,
        "evidenceRefs": [ref],
        "channelCode": channel,
        "products": top,
        "totalPaidCent": result.total_paid_cent,
    }


async def _review(
    context: WorkflowContext,
    profile: str,
    channel: str | None,
    direction: str | None,
) -> dict[str, Any]:
    result = await context.query("channel", None)
    if result.status != "ok" or not result.rows:
        return {"status": "needs_data", "evidenceRefs": []}
    ref = context.record(profile, result, channel)
    row = next((item for item in result.rows if item.code == channel), None)
    if row is None:
        return {"status": "conflict", "evidenceRef": ref, "message": "channel_missing"}
    if direction == "down" and (row.delta_cent is None or row.delta_cent >= 0):
        return {"status": "conflict", "evidenceRef": ref, "message": "direction_mismatch"}
    if direction == "up" and (row.delta_cent is None or row.delta_cent <= 0):
        return {"status": "conflict", "evidenceRef": ref, "message": "direction_mismatch"}
    return {
        "status": "ok",
        "evidenceRef": ref,
        "evidenceRefs": [ref],
        "channelCode": channel,
        "deltaCent": row.delta_cent,
        "periods": context.periods.as_dict(),
    }


def parse_periods(question: str) -> Periods:
    dates = [date.fromisoformat(value) for value in _DATE.findall(question)]
    if len(dates) >= 4:
        return Periods(dates[0], dates[1], dates[2], dates[3])
    if len(dates) == 2:
        return Periods(dates[0], dates[1], dates[1], dates[1] + timedelta(days=7))
    return Periods(DEFAULT_BASELINE[0], DEFAULT_BASELINE[1], DEFAULT_CURRENT[0], DEFAULT_CURRENT[1])


def direct_budget_intent(question: str) -> bool:
    text = question.lower()
    return any(
        marker in text for marker in ("预算调整提案", "预算调整", "budget proposal", "广告预算")
    )


def weekly_intent(question: str) -> bool:
    text = question.lower()
    return any(
        marker in text for marker in ("每周经营复盘", "经营复盘", "例会周报", "weekly review")
    )


__all__ = [
    "DEFAULT_BASELINE",
    "DEFAULT_CURRENT",
    "Evidence",
    "Periods",
    "PROFILES",
    "WorkflowContext",
    "direct_budget_intent",
    "parse_periods",
    "run_profile",
    "weekly_intent",
]
