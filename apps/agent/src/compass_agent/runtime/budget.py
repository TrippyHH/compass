"""Run 级自主预算：派发前准入、模型用量预留与结算。

步数和工具次数按实际执行计数；Token 与费用在模型调用前预留，回执后按逻辑
调用聚合的用量结算。缺失用量保留预留并单独计数，禁止未知消耗绕过上限。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from compass_agent.schemas import BudgetView, ModelUsage

BudgetDimension = Literal["steps", "tool_calls", "tokens", "cost"]


class BudgetExhausted(Exception):
    """派发前预算不足；code 与 dimension 用于终态与页面定位。"""

    def __init__(self, code: str, dimension: BudgetDimension, message: str = "") -> None:
        self.code = code
        self.dimension = dimension
        self.message = message or "本次运行已达到资源上限。"
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class BudgetLimits:
    max_steps: int | None = 20
    max_tool_calls: int = 40
    max_tokens: int = 160_000
    max_cost_micros: int = 500_000
    micros_per_1k_tokens: int = 0
    default_max_tokens: int = 4096


@dataclass(frozen=True, slots=True)
class BudgetReservation:
    tokens: int
    cost_micros: int


class AutonomyBudget:
    """单个 Run 的预算账本；只由 Run 主协程访问。"""

    def __init__(self, limits: BudgetLimits | None = None) -> None:
        self.limits = limits or BudgetLimits()
        self.steps_used = 0
        self.tool_calls_used = 0
        self.tokens_used = 0
        self.cost_micros_used = 0
        self.unknown_usage_calls = 0
        self._reserved_tokens = 0
        self._reserved_cost = 0

    def admit_step(self) -> None:
        if self.limits.max_steps is not None and self.steps_used >= self.limits.max_steps:
            raise BudgetExhausted(
                "step_budget_exhausted", "steps", "本次分析超过最大轮次，已停止。"
            )
        self.steps_used += 1

    def admit_tool(self) -> None:
        if self.tool_calls_used >= self.limits.max_tool_calls:
            raise BudgetExhausted(
                "tool_budget_exhausted", "tool_calls", "本次分析超过工具调用上限，已停止。"
            )
        self.tool_calls_used += 1

    def reserve_model(self, input_bytes: int) -> BudgetReservation:
        # 中文 UTF-8 单字 3 字节而模型 Token 常接近 1 个/字，按 2 字节/Token 保守估算。
        estimate = max(1024, input_bytes // 2) + self.limits.default_max_tokens
        if self.tokens_used + self._reserved_tokens + estimate > self.limits.max_tokens:
            raise BudgetExhausted(
                "token_budget_exhausted", "tokens", "本次分析超过 Token 上限，已停止。"
            )
        cost = estimate * self.limits.micros_per_1k_tokens // 1000
        if self.limits.micros_per_1k_tokens and (
            self.cost_micros_used + self._reserved_cost + cost > self.limits.max_cost_micros
        ):
            raise BudgetExhausted("cost_budget_exhausted", "cost", "本次分析超过费用上限，已停止。")
        self._reserved_tokens += estimate
        self._reserved_cost += cost
        return BudgetReservation(tokens=estimate, cost_micros=cost)

    def release_model(self, reservation: BudgetReservation) -> None:
        """调用在发送前失败时释放预留；已发送的调用继续保留。"""

        self._reserved_tokens = max(0, self._reserved_tokens - reservation.tokens)
        self._reserved_cost = max(0, self._reserved_cost - reservation.cost_micros)

    def settle_model(self, reservation: BudgetReservation, usage: ModelUsage | None) -> None:
        self.release_model(reservation)
        if usage is None or usage.input_tokens is None or usage.output_tokens is None:
            # 缺失用量按预留入账，保持确定性且不放宽后续准入。
            self.tokens_used += reservation.tokens
            self.cost_micros_used += reservation.cost_micros
            self.unknown_usage_calls += 1
            return
        actual = usage.input_tokens + usage.output_tokens + (usage.reasoning_tokens or 0)
        self.tokens_used += actual
        self.cost_micros_used += actual * self.limits.micros_per_1k_tokens // 1000

    def snapshot(self) -> BudgetView:
        return BudgetView(
            steps_limit=self.limits.max_steps,
            steps_used=self.steps_used,
            tool_calls_limit=self.limits.max_tool_calls,
            tool_calls_used=self.tool_calls_used,
            tokens_limit=self.limits.max_tokens,
            tokens_used=self.tokens_used,
            cost_micros_limit=self.limits.max_cost_micros,
            cost_micros_used=self.cost_micros_used,
            unknown_usage_calls=self.unknown_usage_calls,
        )

    def restore(self, settled: BudgetView) -> None:
        """步骤边界没有在途预留，恢复已结算用量并沿用当前准入上限。"""
        self.steps_used = settled.steps_used
        self.tool_calls_used = settled.tool_calls_used
        self.tokens_used = settled.tokens_used
        self.cost_micros_used = settled.cost_micros_used
        self.unknown_usage_calls = settled.unknown_usage_calls


__all__ = [
    "AutonomyBudget",
    "BudgetExhausted",
    "BudgetLimits",
    "BudgetReservation",
]
