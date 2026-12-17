"""Verify only full, current-Run Retail results and structured claims."""

import re
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter

from compass_agent.execution_context import uuid4
from compass_agent.harness.autonomy import AutonomyStopped
from compass_agent.schemas import (
    ChannelRunParams,
    ProductRunParams,
    RunContractModel,
    RunMoney,
    RunUUID,
    RunVerifiedSummary,
    ToolDefinition,
    ToolFunction,
)
from compass_agent.tools.builtin.retail.handler import (
    PreparedRetailCall,
    RetailQueryResult,
    RetailRow,
)

type QueryParams = ChannelRunParams | ProductRunParams
type QueryKey = tuple[str, str, str, str, str, str]


def query_key(params: QueryParams) -> QueryKey:
    comparison = params.compare_to
    return (
        params.dimension,
        params.period.start,
        params.period.end,
        comparison.start if comparison else "",
        comparison.end if comparison else "",
        params.channel_code if isinstance(params, ProductRunParams) else "",
    )


class Fact(RunContractModel):
    code: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
    paid_cent: RunMoney = Field(alias="paidCent")
    compare_paid_cent: RunMoney = Field(alias="comparePaidCent")
    delta_cent: RunMoney = Field(alias="deltaCent")


class ChannelClaim(RunContractModel):
    kind: Literal["channel_compare"]
    channel_query_id: RunUUID = Field(alias="channelQueryId")
    channel: Fact


class ProductClaim(RunContractModel):
    kind: Literal["product_contribution"]
    channel_query_id: RunUUID = Field(alias="channelQueryId")
    channel: Fact
    product_query_id: RunUUID = Field(alias="productQueryId")
    products: list[Fact] = Field(min_length=1, max_length=3)


SUBMISSION = TypeAdapter(Annotated[ChannelClaim | ProductClaim, Field(discriminator="kind")])


def submit_tool() -> ToolDefinition:
    return ToolDefinition(
        function=ToolFunction(
            name="submit_analysis",
            description="提交结构化渠道对比或商品贡献，金额为整数分字符串，引用已核验查询。",
            parameters={"type": "object", **SUBMISSION.json_schema(by_alias=True)},
        )
    )


class VerificationFailure(Exception):
    def __init__(
        self,
        level: Literal["step", "run"],
        layer: Literal["rule", "schema", "tool_result"],
        code: str,
    ):
        self.level: Literal["step", "run"] = level
        self.layer: Literal["rule", "schema", "tool_result"] = layer
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class VerifiedQuery:
    id: str
    step_id: str
    tool_call_id: str
    result: RetailQueryResult

    @property
    def ranked(self) -> list[RetailRow]:
        return sorted(
            self.result.rows,
            key=lambda row: (
                -abs(row.delta_cent) if row.delta_cent is not None else -row.paid_cent,
                row.code,
            ),
        )

    def summary(self) -> RunVerifiedSummary:
        params = self.result.params
        return RunVerifiedSummary(
            queryId=self.id,
            stepId=self.step_id,
            toolCallId=self.tool_call_id,
            dimension=self.result.dimension,
            period=params.period,
            compareTo=params.compare_to,
            channelCode=params.channel_code if isinstance(params, ProductRunParams) else None,
            rowCount=len(self.result.rows),
            paidCent=str(sum(row.paid_cent for row in self.result.rows)),
            comparePaidCent=str(sum(row.compare_paid_cent or 0 for row in self.result.rows))
            if params.compare_to
            else None,
        )


def fact(row: RetailRow) -> Fact:
    return Fact(
        code=row.code,
        paidCent=str(row.paid_cent),
        comparePaidCent=str(row.compare_paid_cent),
        deltaCent=str(row.delta_cent),
    )


class Verifier:
    def __init__(self) -> None:
        self.by_key: dict[QueryKey, VerifiedQuery] = {}
        self.by_id: dict[str, VerifiedQuery] = {}

    def observe(
        self, prepared: PreparedRetailCall, result: RetailQueryResult, step_id: str
    ) -> tuple[VerifiedQuery, bool]:
        if (
            prepared.params is None
            or result.params != prepared.params
            or result.dimension != prepared.params.dimension
        ):
            raise VerificationFailure("step", "rule", "query_scope_mismatch")
        key = query_key(prepared.params)
        previous = self.by_key.get(key)
        if result.status == "error":
            raise VerificationFailure(
                "step", "tool_result", result.error_code or "retail_query_failed"
            )
        compared = result.params.compare_to is not None
        if (
            len(result.rows) > 200
            or (result.status == "ok") != bool(result.rows)
            or len({row.code for row in result.rows}) != len(result.rows)
            or any(not self._valid_row(row, compared) for row in result.rows)
        ):
            raise VerificationFailure("step", "schema", "invalid_result_shape")
        if (
            result.status == "empty"
            or not result.base_covered
            or (compared and not result.comparison_covered)
        ):
            if previous:
                self._dispute(key, previous)
            raise VerificationFailure(
                "step",
                "tool_result",
                "empty" if result.status == "empty" else "missing_period_data",
            )
        evidence = VerifiedQuery(str(uuid4()), step_id, prepared.tool_call_id, result)
        if previous:
            if [self._numbers(row) for row in previous.ranked] != [
                self._numbers(row) for row in evidence.ranked
            ]:
                self._dispute(key, previous)
            return previous, False
        self.by_key[key] = evidence
        self.by_id[evidence.id] = evidence
        return evidence, True

    def _dispute(self, key: QueryKey, previous: VerifiedQuery) -> None:
        del self.by_key[key]
        del self.by_id[previous.id]
        raise AutonomyStopped("evidence_conflict")

    @staticmethod
    def _numbers(row: RetailRow) -> tuple:
        return row.code, row.paid_cent, row.compare_paid_cent, row.delta_cent

    @staticmethod
    def _valid_row(row: RetailRow, compared: bool) -> bool:
        if (
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", row.code)
            or type(row.paid_cent) is not int
            or not 0 <= row.paid_cent < 10**17
        ):
            return False
        if not compared:
            return row.compare_paid_cent is None and row.delta_cent is None
        return (
            type(row.compare_paid_cent) is int
            and 0 <= row.compare_paid_cent < 10**17
            and type(row.delta_cent) is int
            and row.delta_cent == row.compare_paid_cent - row.paid_cent
        )

    def submit(
        self, claim: ChannelClaim | ProductClaim
    ) -> tuple[VerifiedQuery, VerifiedQuery | None]:
        channel = self.by_id.get(claim.channel_query_id)
        if (
            channel is None
            or channel.result.dimension != "channel"
            or not channel.result.params.compare_to
        ):
            raise VerificationFailure("run", "rule", "channel_source_invalid")
        leading = channel.ranked[0]
        if fact(leading) != claim.channel:
            raise VerificationFailure("run", "tool_result", "channel_claim_mismatch")
        if isinstance(claim, ChannelClaim):
            return channel, None
        product = self.by_id.get(claim.product_query_id)
        params = product.result.params if product else None
        channel_params = channel.result.params
        if (
            product is None
            or not isinstance(params, ProductRunParams)
            or (params.period, params.compare_to, params.channel_code)
            != (channel_params.period, channel_params.compare_to, leading.code)
        ):
            raise VerificationFailure("run", "rule", "product_source_invalid")
        if [fact(row) for row in product.ranked[:3]] != claim.products:
            raise VerificationFailure("run", "tool_result", "product_claim_mismatch")
        return channel, product

    def partial(self) -> list[RunVerifiedSummary]:
        newest = {}
        for item in self.by_id.values():
            newest[item.result.dimension] = item
        return [item.summary() for item in newest.values()]


def format_retail_money(amount: int) -> str:
    sign = "-" if amount < 0 else ""
    yuan, fen = divmod(abs(amount), 100)
    return f"{sign}{yuan:,}.{fen:02d} 元"


def render_answer(channel: VerifiedQuery, product: VerifiedQuery | None) -> str:
    params = channel.result.params
    compare = params.compare_to
    assert compare is not None
    leading = channel.ranked[0]
    assert leading.compare_paid_cent is not None and leading.delta_cent is not None
    answer = (
        f"基准期 [{params.period.start}, {params.period.end})，"
        f"比较期 [{compare.start}, {compare.end})。\n\n"
        f"按变化绝对值排序，**{leading.code}** 渠道的实付金额变化最大，"
        f"从 {format_retail_money(leading.paid_cent)} "
        f"到 {format_retail_money(leading.compare_paid_cent)}，"
        f"变化 {format_retail_money(leading.delta_cent)}。"
    )
    if product is not None:
        lines = []
        for row in product.ranked[:3]:
            assert row.delta_cent is not None
            name = " ".join(row.name.split())
            label = row.code
            if name and name != row.code:
                if len(name) > 160:
                    name = f"{name[:159]}…"
                escaped_name = re.sub(r"([\\`*_\[\]<>&~])", r"\\\1", name)
                label = f"**{escaped_name}**（{row.code}）"
            lines.append(f"- {label}，变化 {format_retail_money(row.delta_cent)}")
        answer += "\n\n商品贡献按变化绝对值排序\n\n" + "\n".join(lines)
    return answer
