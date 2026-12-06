"""受控执行的 Run 内协调层：计划动作、结论验证、记录与终态素材。

执行器负责模型循环与工具分发；这里负责把一次动作转换成可回填的观察，维护
计划版本、事项执行记录与验证结果，并给出唯一的停止判断。
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from compass_agent.schemas import (
    PlanUpdated,
    RunFailed,
    RunHandoff,
    RunPacketEvent,
    ToolCall,
    VerificationFinished,
    VerifiedClaimView,
    VerifiedStepView,
)

from . import retail
from .budget import AutonomyBudget
from .plan import ExecutionPlan, PlanError, parse_todo_request
from .stop_policy import StopDecision, StopPolicy
from .verifier import StepRecord, VerificationResult, Verifier

Emit = Callable[[RunPacketEvent], Awaitable[None]]

TODO_TOOL = "todo_write"
SUBMIT_TOOL = "submit_analysis"
BUSINESS_TOOLS = frozenset({"retail_sales", "retail_catalog", "retail_sql"})
PLAN_OBSERVATION_BYTES = 4096


@dataclass(frozen=True, slots=True)
class AcceptedConclusion:
    conclusion: str
    claims: tuple[VerifiedClaimView, ...]


@dataclass(slots=True)
class Observation:
    """一次受控工具动作的结果；执行器据此写 tool 消息并发送事件。"""

    status: str
    observation: str
    error_code: str | None = None
    conclusion: AcceptedConclusion | None = None


@dataclass(slots=True)
class ControlledRun:
    plan: ExecutionPlan = field(default_factory=ExecutionPlan)
    budget: AutonomyBudget = field(default_factory=AutonomyBudget)
    stop: StopPolicy = field(default_factory=StopPolicy)
    verifier: Verifier = field(default_factory=Verifier)
    emit: Emit | None = None
    sources: dict[str, retail.RetailQueryResult] = field(default_factory=dict)
    records: dict[str, list[StepRecord]] = field(default_factory=dict)
    verified_steps: list[VerifiedStepView] = field(default_factory=list)
    pending_stop: StopDecision | None = None
    last_verification: VerificationResult | None = None

    @property
    def has_results(self) -> bool:
        return any(result.status == "ok" for result in self.sources.values())

    # -- 计划 -------------------------------------------------------------

    async def handle_todo(self, call: ToolCall, *, step: int) -> Observation:
        try:
            request = parse_todo_request(call.function.arguments)
        except PlanError as exc:
            await self._emit_plan(False, exc.message)
            return self._error(exc.code, exc.message, action="unknown")

        if request.action == "complete" and request.todo_id:
            verification = self.verifier.verify_step(
                self.plan,
                request.todo_id,
                self.records.get(request.todo_id, []),
                run_has_results=self.has_results,
            )
            if not verification.ok:
                self.last_verification = verification
                await self._emit_verification(verification, call.id)
                await self._emit_plan(False, verification.reason)
                self._record_verification(verification)
                return self._error(
                    "verification_failed",
                    verification.reason,
                    action=request.action,
                )

        next_plan, outcome = self.plan.apply(request, step=step)
        if not outcome.accepted:
            await self._emit_plan(False, outcome.message)
            return self._error(
                outcome.error_code or "plan_rejected", outcome.message, action=request.action
            )

        self.plan = next_plan
        self.stop.record_plan_change(structural=outcome.structural)
        if request.action == "complete" and request.todo_id:
            item = self.plan.item(request.todo_id)
            if item is not None:
                self.verified_steps.append(
                    VerifiedStepView(
                        todo_id=item.id,
                        title=item.title,
                        summary=(item.reason or "已完成并核验")[:200],
                    )
                )
                self.last_verification = VerificationResult.passed("step")
                await self._emit_verification(self.last_verification, call.id)
        await self._emit_plan(True, self._plan_message(request.action))
        return Observation(
            status="ok",
            observation=_plan_observation(self.plan, action=request.action),
            conclusion=None,
        )

    async def handle_submit(self, call: ToolCall) -> Observation:
        try:
            arguments = json.loads(call.function.arguments or "{}")
        except ValueError:
            arguments = None
        if not isinstance(arguments, dict):
            verification = VerificationResult.failed(
                "conclusion", "schema", "结论参数不是有效的 JSON 对象。"
            )
        else:
            verification = self.verifier.verify_conclusion(arguments, self.sources)
        self.last_verification = verification
        await self._emit_verification(verification, call.id)
        self._record_verification(verification)
        if not verification.ok:
            return self._error(
                "verification_failed",
                verification.reason,
                action="submit",
            )
        conclusion = str(arguments.get("conclusion", "")) if isinstance(arguments, dict) else ""
        return Observation(
            status="ok",
            observation=json.dumps(
                {"tool": SUBMIT_TOOL, "status": "ok", "accepted": True},
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            conclusion=AcceptedConclusion(conclusion=conclusion, claims=verification.claims),
        )

    # -- 业务工具前置 -----------------------------------------------------

    def business_block(self, *, plan_required: bool) -> tuple[str, str] | None:
        """计划存在时，业务调用必须归属一个就绪事项；否则返回错误码与原因。"""

        if plan_required and not self.plan.has_plan:
            return (
                "plan_required",
                "本次运行要求先登记计划：请先调用 todo_write 提交计划并选择就绪事项。",
            )
        if not self.plan.has_plan:
            return None
        item = self.plan.item(self.plan.active_id)
        if item is None or item.status != "in_progress":
            return (
                "todo_not_selected",
                "计划已建立：请先用 todo_write 的 select 选择一个就绪事项再调用业务工具。",
            )
        unmet = [
            dep
            for dep in item.depends_on
            if self.plan.status_of(dep) not in {"completed", "skipped"}
        ]
        if unmet:
            return (
                "dependency_unmet",
                f"{item.id} 依赖未完成：{', '.join(unmet)}。",
            )
        return None

    def register_query(self, call: ToolCall, result: retail.RetailQueryResult) -> None:
        self.sources[call.id] = result

    def note_result(self, tool_call_id: str, tool_name: str, status: str) -> None:
        item = self.plan.item(self.plan.active_id)
        if item is None:
            return
        record = StepRecord(
            tool_call_id=tool_call_id,
            tool_name=tool_name,
            status=status,  # type: ignore[arg-type]
        )
        self.records.setdefault(item.id, []).append(record)

    # -- 发布与终止 -------------------------------------------------------

    def verify_plain(self, answer: str) -> VerificationResult:
        return self.verifier.verify_plain_answer(answer, has_results=self.has_results)

    def record_verification(self, verification: VerificationResult) -> None:
        self._record_verification(verification)

    def _record_verification(self, verification: VerificationResult) -> None:
        decision = self.stop.record_verification(
            ok=verification.ok,
            reason_code=verification.reason_code,
            reason=verification.reason,
        )
        if decision is not None:
            self.pending_stop = decision

    def consume_stop(self) -> StopDecision | None:
        decision = self.pending_stop
        self.pending_stop = None
        return decision

    def failure(self, code: str, message: str, *, stop_reason: str | None = None) -> RunFailed:
        return RunFailed(
            error_code=code,
            message=message,
            stop_reason=stop_reason or code,
            plan=self.plan.view() if self.plan.has_plan else None,
            budget=self.budget.snapshot(),
        )

    def handoff(self, message: str, *, partial_answer: str | None = None) -> RunHandoff:
        return RunHandoff(
            message=message,
            plan=self.plan.view() if self.plan.has_plan else None,
            budget=self.budget.snapshot(),
            verified_steps=list(self.verified_steps),
            partial_answer=partial_answer[:32768] if partial_answer else None,
        )

    def terminal_extra(self) -> dict[str, Any]:
        return {
            "plan": self.plan.view() if self.plan.has_plan else None,
            "budget": self.budget.snapshot(),
            "verified": list(self.last_verification.claims) if self.last_verification else [],
        }

    # -- 事件 -------------------------------------------------------------

    async def emit_plan(self, accepted: bool, message: str) -> None:
        await self._emit_plan(accepted, message)

    async def emit_verification(self, verification: VerificationResult) -> None:
        await self._emit_verification(verification, None)

    async def _emit_plan(self, accepted: bool, message: str) -> None:
        if self.emit is None:
            return
        await self.emit(
            PlanUpdated(
                accepted=accepted,
                version=self.plan.version,
                plan=self.plan.view() if self.plan.has_plan else None,
                message=message[:400],
            )
        )

    async def _emit_verification(
        self, verification: VerificationResult, tool_call_id: str | None
    ) -> None:
        if self.emit is None:
            return
        await self.emit(
            VerificationFinished(
                target=verification.target,
                status=verification.status,
                layer=verification.layer,
                tool_call_id=tool_call_id,
                reason=verification.reason[:400],
                reason_code=verification.reason_code,
            )
        )

    @staticmethod
    def _error(code: str, message: str, *, action: str) -> Observation:
        payload = {
            "tool": TODO_TOOL if action != "submit" else SUBMIT_TOOL,
            "status": "error",
            "errorCode": code,
            "message": message[:400],
        }
        return Observation(
            status="error",
            observation=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            error_code=code,
        )

    @staticmethod
    def _plan_message(action: str) -> str:
        return {
            "replace": "计划已接受。",
            "select": "事项已选中。",
            "complete": "事项已完成。",
            "skip": "事项已跳过。",
        }.get(action, "计划已更新。")


def _plan_observation(plan: ExecutionPlan, *, action: str) -> str:
    """计划观察的紧凑视图；标题截断以保证与 Retail 观察相近的有界大小。"""

    payload = {
        "tool": TODO_TOOL,
        "status": "ok",
        "action": action,
        "version": plan.version,
        "activeId": plan.active_id,
        "items": [
            {
                "id": item.id,
                "title": item.title[:80],
                "status": item.status,
                "dependsOn": list(item.depends_on),
            }
            for item in plan.items
        ],
    }
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    while len(text.encode("utf-8")) > PLAN_OBSERVATION_BYTES and payload["items"]:
        payload["items"] = payload["items"][:-1]
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return text


__all__ = [
    "BUSINESS_TOOLS",
    "SUBMIT_TOOL",
    "TODO_TOOL",
    "AcceptedConclusion",
    "ControlledRun",
    "Observation",
]
