"""确定性停止规则：连续失败、重复调用、无进展、执行超时与人工移交。"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Literal

StopReason = Literal[
    "consecutive_failures",
    "repeated_call",
    "no_progress",
    "manual_review",
    "execution_timeout",
]
_WHITESPACE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class StopConfig:
    max_consecutive_failures: int = 3
    max_identical_calls: int = 2
    max_steps_without_progress: int = 3
    handoff_on: frozenset[str] = frozenset({"evidence_conflict"})


@dataclass(frozen=True, slots=True)
class StopDecision:
    reason: StopReason
    message: str


@dataclass(frozen=True, slots=True)
class StopProgress:
    consecutive_failures: int
    steps_without_progress: int
    calls: dict[str, int]
    last_failure: str


class StopPolicy:
    """按事件增量维护计数；只做判断，不负责提交终态。"""

    def __init__(self, config: StopConfig | None = None) -> None:
        self.config = config or StopConfig()
        self._consecutive_failures = 0
        self._steps_without_progress = 0
        self._calls: dict[str, int] = {}
        self._last_failure = ""

    def snapshot(self) -> StopProgress:
        return StopProgress(
            self._consecutive_failures,
            self._steps_without_progress,
            dict(self._calls),
            self._last_failure,
        )

    def restore(self, progress: StopProgress) -> None:
        self._consecutive_failures = progress.consecutive_failures
        self._steps_without_progress = progress.steps_without_progress
        self._calls = dict(progress.calls)
        self._last_failure = progress.last_failure

    def before_step(self) -> StopDecision | None:
        if self._steps_without_progress >= self.config.max_steps_without_progress:
            return StopDecision(
                "no_progress",
                f"连续 {self._steps_without_progress} 步没有产生可验证进展，已停止。",
            )
        return None

    def begin_step(self) -> None:
        self._steps_without_progress += 1

    def record_progress(self) -> None:
        self._steps_without_progress = 0

    def record_step_success(self) -> None:
        """一次校验通过或计划结构性变化都代表进展。"""

        self._consecutive_failures = 0
        self.record_progress()

    def record_plan_change(self, *, structural: bool) -> None:
        if structural:
            self.record_step_success()

    def check_call(self, tool_name: str, arguments: str) -> StopDecision | None:
        count = self._calls.get(_signature(tool_name, arguments), 0)
        if count >= self.config.max_identical_calls:
            return StopDecision(
                "repeated_call",
                f"同一调用已重复 {count} 次，停止继续派发。",
            )
        return None

    def record_call(
        self, tool_name: str, arguments: str, *, ok: bool, reason: str = ""
    ) -> StopDecision | None:
        signature = _signature(tool_name, arguments)
        self._calls[signature] = self._calls.get(signature, 0) + 1
        if ok:
            self.record_step_success()
            return None
        return self.record_failure(reason or tool_name)

    def record_failure(self, reason: str = "") -> StopDecision | None:
        self._consecutive_failures += 1
        if reason:
            self._last_failure = reason[:300]
        if self._consecutive_failures >= self.config.max_consecutive_failures:
            detail = f"最后一次失败原因：{self._last_failure}。" if self._last_failure else ""
            return StopDecision(
                "consecutive_failures",
                f"连续 {self._consecutive_failures} 次失败，已停止。{detail}",
            )
        return None

    def record_verification(
        self,
        *,
        ok: bool,
        reason_code: str | None = None,
        reason: str = "",
    ) -> StopDecision | None:
        if ok:
            self.record_step_success()
            return None
        if reason_code is not None and reason_code in self.config.handoff_on:
            return StopDecision("manual_review", "证据冲突需要人工介入，已交还控制权。")
        return self.record_failure(reason or reason_code or "验证未通过")

    def handoff(self, message: str = "") -> StopDecision:
        return StopDecision("manual_review", message or "验证结果需要人工介入，已交还控制权。")


def _signature(tool_name: str, arguments: str) -> str:
    """规范化工具名与参数，确保空白/键顺序不影响重复调用判断。"""

    try:
        parsed = json.loads(arguments or "{}")
    except ValueError:
        normalized = _WHITESPACE.sub("", arguments or "")
    else:
        normalized = json.dumps(parsed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(f"{tool_name}\n{normalized}".encode()).hexdigest()
    return digest[:32]


__all__ = ["StopConfig", "StopDecision", "StopPolicy", "StopReason"]
