"""Preflight, policy, approval, budget and serial/parallel dispatch."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal
from uuid import UUID, uuid5

from compass_agent.schemas import ToolCall

from .contracts import (
    ApprovalProposal,
    ApprovalRequired,
    ToolEffectUnconfirmed,
    ToolInvocation,
    ToolOutcome,
    ToolRejected,
)
from .registry import ToolRegistry

BatchMode = Literal["serial", "parallel"]
FailureMode = Literal["stop", "continue"]


@dataclass(frozen=True, slots=True)
class BatchOutcome:
    outcomes: list[ToolOutcome | ToolRejected]


class ToolDispatcher:
    def __init__(self, registry: ToolRegistry, *, max_concurrency: int = 3) -> None:
        self.registry = registry
        self.max_concurrency = max(1, max_concurrency)

    def preflight(
        self, call: ToolCall, invocation: ToolInvocation, *, approved_action_id: UUID | None = None
    ) -> dict:
        spec = self.registry.get(call.function.name)
        if spec is None:
            raise ToolRejected("unknown_tool", "工具未注册。")
        try:
            arguments = json.loads(call.function.arguments or "{}")
        except ValueError as exc:
            raise ToolRejected("invalid_tool_arguments", "工具参数不是有效 JSON。") from exc
        if not isinstance(arguments, dict):
            raise ToolRejected("invalid_tool_arguments", "工具参数必须是对象。")
        required = spec.definition.function.parameters.get("required", [])
        if any(key not in arguments for key in required):
            raise ToolRejected("invalid_tool_arguments", "工具参数缺少必填字段。")
        if (
            spec.policy.effect in {"external_write", "unknown"}
            or spec.policy.approval == "required"
        ):
            # 相同 Run、步骤和调用参数重试时沿用原审批标识，参数变化则需重新批准。
            identity = json.dumps(
                [str(invocation.step_id), call.id, spec.name, arguments],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            action_id = uuid5(invocation.run_id, identity)
            # 调用方从已批准记录取得编号，派发前再核对当前工具和完整参数。
            if approved_action_id == action_id:
                return arguments
            raise ApprovalRequired(
                ApprovalProposal(
                    approval_id=action_id,
                    tool_name=spec.name,
                    effect=spec.policy.effect,
                    arguments_preview=json.dumps(arguments, ensure_ascii=False)[:800],
                )
            )
        return arguments

    async def dispatch(
        self,
        call: ToolCall,
        invocation: ToolInvocation,
        *,
        approved_action_id: UUID | None = None,
    ) -> ToolOutcome:
        spec = self.registry.get(call.function.name)
        if spec is None:
            raise ToolRejected("unknown_tool", "工具未注册。")
        arguments = self.preflight(call, invocation, approved_action_id=approved_action_id)
        budget = invocation.budget
        if budget is not None:
            budget.admit_tool()
        action_id = (
            approved_action_id if spec.policy.effect in {"external_write", "unknown"} else None
        )
        # 批量调用可共享输入上下文；每个处理器只接收自己的调用和动作编号。
        scoped = replace(invocation, tool_call_id=call.id, action_id=approved_action_id)
        try:
            outcome = await spec.handler(arguments, scoped)
        except Exception as exc:
            # 进入处理器后，错误本身无法证明远端动作未生效。
            if action_id is not None:
                raise ToolEffectUnconfirmed(action_id) from exc
            if isinstance(exc, ToolRejected):
                raise
            raise ToolRejected("tool_failed", "工具执行失败。") from exc
        if action_id is not None and outcome.status == "error":
            raise ToolEffectUnconfirmed(action_id)
        return outcome

    async def dispatch_batch(
        self,
        calls: Sequence[ToolCall],
        invocation: ToolInvocation,
        *,
        mode: BatchMode = "serial",
        failure_mode: FailureMode = "stop",
    ) -> BatchOutcome:
        # 整批先预检；任一项待审时整批零派发。
        for call in calls:
            self.preflight(call, invocation)
        outcomes: list[ToolOutcome | ToolRejected | None] = [None] * len(calls)

        async def one(index: int, call: ToolCall) -> None:
            try:
                outcomes[index] = await self.dispatch(call, invocation)
            except ToolRejected as exc:
                outcomes[index] = exc
                if failure_mode == "stop":
                    raise

        if mode == "serial":
            for index, call in enumerate(calls):
                try:
                    await one(index, call)
                except ToolRejected:
                    if failure_mode == "stop":
                        break
        else:
            semaphore = asyncio.Semaphore(self.max_concurrency)

            async def bounded(index: int, call: ToolCall) -> None:
                async with semaphore:
                    await one(index, call)

            tasks = [asyncio.create_task(bounded(index, call)) for index, call in enumerate(calls)]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            if failure_mode == "stop":
                for result in results:
                    if isinstance(result, ToolRejected):
                        break
        return BatchOutcome(
            outcomes=[
                item if item is not None else ToolRejected("not_dispatched", "未派发。")
                for item in outcomes
            ]
        )


__all__ = ["BatchMode", "BatchOutcome", "FailureMode", "ToolDispatcher"]
