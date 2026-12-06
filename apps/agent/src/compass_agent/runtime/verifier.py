"""独立验证：步骤完成条件与关键经营结论。

不引入模型评审。规则层检查动作与来源，Schema 层检查协议结构，工具结果层
把金额、排名和时窗与同一 Run 的真实查询结果逐条对照。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

from compass_agent.schemas import StrictModel, VerifiedClaimView
from pydantic import ConfigDict, Field, ValidationError, model_validator

from . import retail
from .plan import ExecutionPlan

VerificationLayer = Literal["rule", "schema", "tool_result"]
VerificationTarget = Literal["step", "conclusion"]

_MONEY = re.compile(r"\d[\d,]*\.\d{2}\s*元")
_PERCENT = re.compile(r"\d+(?:\.\d+)?\s*%")
_CHANNEL = re.compile(r"^[A-Z0-9_]{1,24}$")
_CLAIM_KINDS = {
    "total_amount",
    "channel_amount",
    "product_amount",
    "channel_ranking",
    "product_ranking",
}


class VerificationResult:
    """一次验证的不可变结果；失败时 layer 与 reason 直接回填给模型。"""

    __slots__ = ("target", "status", "layer", "reason", "reason_code", "claims")

    target: VerificationTarget
    status: Literal["ok", "failed"]
    layer: VerificationLayer | None
    reason: str
    reason_code: str | None
    claims: tuple[VerifiedClaimView, ...]

    def __init__(
        self,
        target: VerificationTarget,
        status: Literal["ok", "failed"],
        layer: VerificationLayer | None,
        reason: str = "",
        reason_code: str | None = None,
        claims: tuple[VerifiedClaimView, ...] = (),
    ) -> None:
        self.target = target
        self.status = status
        self.layer = layer
        self.reason = reason
        self.reason_code = reason_code
        self.claims = claims

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @classmethod
    def passed(
        cls, target: VerificationTarget, claims: tuple[VerifiedClaimView, ...] = ()
    ) -> VerificationResult:
        return cls(target, "ok", None, claims=claims)

    @classmethod
    def failed(
        cls,
        target: VerificationTarget,
        layer: VerificationLayer,
        reason: str,
        *,
        reason_code: str | None = None,
    ) -> VerificationResult:
        return cls(target, "failed", layer, reason, reason_code)


@dataclass(frozen=True, slots=True)
class StepRecord:
    """事项选中后发生的一次工具结果，按原 tool_call_id 记录。"""

    tool_call_id: str
    tool_name: str
    status: Literal["ok", "empty", "error"]


class ClaimPeriod(StrictModel):
    start: str = Field(min_length=10, max_length=10)
    end: str = Field(min_length=10, max_length=10)


class ClaimInput(StrictModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    kind: str
    amount_cent: int | None = Field(default=None, alias="amountCent", ge=0)
    channel_code: str | None = Field(default=None, alias="channelCode")
    ranking: list[str] | None = Field(default=None, max_length=8)
    period: ClaimPeriod

    @model_validator(mode="after")
    def validate_shape(self):
        if self.kind not in _CLAIM_KINDS:
            raise ValueError("unsupported claim kind")
        if self.kind in {"total_amount", "channel_amount", "product_amount"}:
            if self.amount_cent is None:
                raise ValueError("amount claim requires amountCent")
        if self.kind in {"channel_amount", "product_amount"}:
            if not self.channel_code or not _CHANNEL.match(self.channel_code):
                raise ValueError("amount claim requires channelCode")
        if self.kind in {"channel_ranking", "product_ranking"}:
            if not self.ranking:
                raise ValueError("ranking claim requires ranking")
        return self


class SubmitAnalysisPayload(StrictModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    conclusion: str = Field(min_length=1, max_length=8000)
    claims: list[ClaimInput] = Field(min_length=1, max_length=12)
    source_query_ids: list[str] = Field(alias="sourceQueryIds", min_length=1, max_length=8)


class Verifier:
    """无状态验证器；计划与查询结果由 ControlledRun 传入。"""

    def verify_step(
        self,
        plan: ExecutionPlan,
        todo_id: str,
        records: list[StepRecord],
        *,
        run_has_results: bool = False,
    ) -> VerificationResult:
        item = plan.item(todo_id)
        if item is None:
            return VerificationResult.failed("step", "rule", "计划中没有该事项。")
        if plan.active_id != item.id or item.status != "in_progress":
            return VerificationResult.failed("step", "rule", "只能验证当前选中并执行中的事项。")
        successful = [record for record in records if record.status == "ok"]
        # 中途建立计划时，之前的成功观察可以复用；否则必须有事事项级成功结果。
        if not successful and not run_has_results:
            return VerificationResult.failed(
                "step",
                "tool_result",
                "该事项尚未产生成功的工具结果，不能确认完成。",
            )
        return VerificationResult.passed("step")

    def verify_conclusion(
        self,
        arguments: dict,
        results: dict[str, retail.RetailQueryResult],
    ) -> VerificationResult:
        try:
            payload = SubmitAnalysisPayload.model_validate(arguments)
        except ValidationError:
            return VerificationResult.failed(
                "conclusion", "schema", "结论或 claims 结构不符合协议。"
            )

        sources: list[retail.RetailQueryResult] = []
        for query_id in payload.source_query_ids:
            source = results.get(query_id)
            if source is None or source.status == "error":
                available = sorted(results)[:8]
                hint = ", ".join(available) if available else "无（请先调用 retail_sales）"
                return VerificationResult.failed(
                    "conclusion",
                    "rule",
                    (
                        f"来源查询 {query_id} 不存在或未成功。sourceQueryIds 必须是本次 "
                        f"retail_sales 调用 ID；可用来源：{hint}。"
                    )[:400],
                    reason_code="source_query_invalid",
                )
            sources.append(source)

        claims: list[VerifiedClaimView] = []
        for claim in payload.claims:
            try:
                period = _period(claim.period)
            except ValueError:
                return VerificationResult.failed(
                    "conclusion", "schema", "claim.period 不是有效日期区间。"
                )
            candidates: list[tuple[retail.RetailQueryResult, str]] = []
            for source in sources:
                basis = _basis(source, period)
                if basis is not None:
                    candidates.append((source, basis))
            if not candidates:
                available = _available_periods(sources)
                return VerificationResult.failed(
                    "conclusion",
                    "rule",
                    (
                        f"声明时窗 {period[0].isoformat()} 至 {period[1].isoformat()} "
                        f"与来源查询不匹配。可用时窗：{available}。"
                    )[:400],
                    reason_code="period_mismatch",
                )
            failure = _check_claim(claim, candidates)
            if failure is not None:
                return VerificationResult.failed(
                    "conclusion", "tool_result", failure, reason_code="claim_mismatch"
                )
            claims.append(
                VerifiedClaimView(
                    kind=claim.kind,
                    source_query_ids=list(payload.source_query_ids),
                    detail=_claim_detail(claim),
                )
            )

        conflict = _conflicting_totals(sources)
        if conflict is not None:
            return VerificationResult.failed(
                "conclusion", "tool_result", conflict, reason_code="evidence_conflict"
            )
        return VerificationResult.passed("conclusion", tuple(claims))

    def verify_plain_answer(self, text: str, *, has_results: bool) -> VerificationResult:
        if has_results and (_MONEY.search(text) or _PERCENT.search(text)):
            return VerificationResult.failed(
                "conclusion",
                "rule",
                "回答包含可核对的金额或比例，必须通过 submit_analysis 提交并核对来源。",
                reason_code="verification_required",
            )
        return VerificationResult.passed("conclusion")


def _period(period: ClaimPeriod) -> tuple[date, date]:
    start = date.fromisoformat(period.start)
    end = date.fromisoformat(period.end)
    if start >= end:
        raise ValueError("invalid period")
    return start, end


def _basis(source: retail.RetailQueryResult, period: tuple[date, date]) -> str | None:
    if source.period.start == period[0] and source.period.end == period[1]:
        return "base"
    compare = source.compare
    if compare is not None and compare.start == period[0] and compare.end == period[1]:
        return "compare"
    return None


def _available_periods(sources: list[retail.RetailQueryResult]) -> str:
    labels: set[str] = set()
    for source in sources:
        labels.add(f"{source.period.start.isoformat()}~{source.period.end.isoformat()}")
        if source.compare is not None:
            labels.add(f"{source.compare.start.isoformat()}~{source.compare.end.isoformat()}")
    return "、".join(sorted(labels)[:8]) or "无"


def _check_claim(
    claim: ClaimInput, candidates: list[tuple[retail.RetailQueryResult, str]]
) -> str | None:
    if claim.kind == "total_amount":
        for source, basis in candidates:
            if source.dimension == "product":
                continue
            value = source.total_compare_paid_cent if basis == "compare" else source.total_paid_cent
            if value is not None and value == claim.amount_cent:
                return None
        return "声明总额与来源查询对应时窗的合计不一致。"
    if claim.kind in {"channel_amount", "product_amount"}:
        dimension = "channel" if claim.kind == "channel_amount" else "product"
        for source, basis in candidates:
            if source.dimension != dimension:
                continue
            for row in source.rows:
                if row.code != claim.channel_code:
                    continue
                value = row.compare_paid_cent if basis == "compare" else row.paid_cent
                if value is not None and value == claim.amount_cent:
                    return None
        return f"声明金额与来源查询中的 {claim.channel_code} 不一致。"
    dimension = "channel" if claim.kind == "channel_ranking" else "product"
    expected: list[str] | None = None
    for source, _basis_name in candidates:
        if source.dimension != dimension:
            continue
        expected = [row.code for row in source.rows[: len(claim.ranking or [])]]
        if expected == list(claim.ranking or []):
            return None
    if expected is not None:
        return (
            "声明排名与来源查询返回行顺序不一致。"
            f"期望：{'、'.join(expected)}（排名按来源查询行顺序核对）。"
        )
    return "声明排名与来源查询返回的顺序不一致。"


def _claim_detail(claim: ClaimInput) -> str:
    if claim.amount_cent is not None:
        return f"{claim.channel_code or '合计'} {claim.amount_cent} 分"
    return "排名 " + "、".join(claim.ranking or [])


def _conflicting_totals(sources: list[retail.RetailQueryResult]) -> str | None:
    """同维度、同时窗、同渠道的来源金额必须一致；跨维度不比较。"""

    seen: dict[tuple, dict[str, int]] = {}
    for source in sources:
        key = (
            source.dimension,
            source.period.start,
            source.period.end,
            source.channel_code if source.dimension == "product" else None,
        )
        if source.dimension == "channel":
            values = {"__total__": source.total_paid_cent}
        else:
            values = {row.code: row.paid_cent for row in source.rows}
        previous = seen.setdefault(key, {})
        for code, value in values.items():
            if code in previous and previous[code] != value:
                return f"同一指标 {code} 在两次来源查询中金额不一致，需要人工核对。"
            previous[code] = value
    return None


__all__ = [
    "ClaimInput",
    "StepRecord",
    "SubmitAnalysisPayload",
    "VerificationResult",
    "Verifier",
]
