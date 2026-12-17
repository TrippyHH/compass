"""M2 actions and safe projections for an otherwise unchanged Run loop."""

import json
import re
from dataclasses import dataclass
from typing import Literal

from compass_agent.harness.autonomy import (
    BUDGET_REASONS,
    HUMAN_REASONS,
    AutonomyBudget,
    AutonomyLimits,
    AutonomyStopped,
    StopPolicy,
)
from compass_agent.harness.plan import (
    TODO_ACTION,
    CompleteTodo,
    ExecutionPlan,
    ReplaceTodo,
    SelectTodo,
    SkipTodo,
    TodoDefinition,
    TodoRejected,
)
from compass_agent.harness.verifier import (
    SUBMISSION,
    ChannelClaim,
    ProductClaim,
    VerificationFailure,
    VerifiedQuery,
    Verifier,
    query_key,
)
from compass_agent.schemas import (
    RunAutonomyAction,
    RunAutonomyResult,
    RunContractModel,
    RunExtensionPayload,
    RunPeriod,
    RunResult,
    StreamExtension,
    ToolCall,
)
from compass_agent.settings import AutonomyModelProfile
from compass_agent.tools.builtin.retail.handler import (
    PreparedRetailCall,
    RetailQueryResult,
    parse_tool_arguments,
    retail_observation,
)

type ActionKind = Literal[
    "replace", "select", "complete", "skip", "retail", "database", "submit", "unknown"
]
type ParsedAction = ReplaceTodo | SelectTodo | CompleteTodo | SkipTodo | ChannelClaim | ProductClaim

PLAN_REQUEST = re.compile(
    r"^(?:请先列计划|先列计划|请先列出计划|请先制定计划)(?:$|[\s，。：、,.!?！？:]+)"
)
RETAIL_PLAN_PRESET = (
    "比较 2025-11-17 至 11-23 和 11-24 至 11-30 两周的渠道实付金额，"
    "找到变化最大的渠道，再查询这个渠道的商品贡献并核对前三项。"
)
RETAIL_PLAN_PERIODS = (
    RunPeriod(start="2025-11-17", end="2025-11-24"),
    RunPeriod(start="2025-11-24", end="2025-12-01"),
)


def plan_request(question: str) -> re.Match[str] | None:
    return PLAN_REQUEST.match(question.strip())


def extension(name: str, data: RunContractModel) -> StreamExtension:
    return StreamExtension(
        type="stream.extension",
        payload=RunExtensionPayload(
            name=f"compass.autonomy.{name}",
            version=1,
            required=False,
            data=data.model_dump(mode="json", by_alias=True),
        ),
    )


@dataclass(frozen=True, slots=True)
class ActionOutcome:
    kind: ActionKind
    code: str
    ok: bool = False
    progress: bool = False
    observation: str | None = None
    todo_id: str | None = None
    failure: VerificationFailure | None = None
    submission: tuple[VerifiedQuery, VerifiedQuery | None] | None = None


class ControlledRun:
    def __init__(
        self,
        question: str,
        profiles: tuple[AutonomyModelProfile, ...],
        limits: AutonomyLimits,
        *,
        require_plan: bool = False,
    ) -> None:
        self.budget = AutonomyBudget(profiles, limits)
        self.stop = StopPolicy()
        self.plan = ExecutionPlan()
        self.verifier = Verifier()
        prefix = plan_request(question)
        self.require_plan = require_plan or prefix is not None
        self.preset_periods = (
            RETAIL_PLAN_PERIODS
            if self.require_plan
            and question.strip()[prefix.end() if prefix else 0 :] == RETAIL_PLAN_PRESET
            else None
        )
        self.missing_data = False
        self.empty_queries: set = set()

    def checkpoint_state(self):
        """Plain, versioned business state for the execution persistence port."""
        from pydantic import TypeAdapter

        plan = {
            "version": self.plan.version,
            "firstStep": self.plan.first_step,
            "items": {key: value.model_dump(mode="json") for key, value in self.plan.items.items()},
            "status": self.plan.status.copy(),
            "skips": self.plan.skips.copy(),
            "verified": self.plan.verified.copy(),
            "retired": sorted(self.plan.retired),
            "selected": self.plan.selected,
            "active": self.plan.active,
        }
        verifier = {
            "queries": [
                TypeAdapter(VerifiedQuery).dump_python(value, mode="json")
                for value in self.verifier.by_id.values()
            ],
            "missingData": self.missing_data,
        }
        budget = {
            key: getattr(self.budget, key)
            for key in (
                "steps",
                "tools",
                "tokens",
                "cost_microusd",
                "attempts",
                "unknown_attempts",
                "reason",
            )
        }
        return {"plan": plan, "verifier": verifier, "budget": budget}

    @staticmethod
    def parse(call: ToolCall) -> ParsedAction:
        value = parse_tool_arguments(call.function.arguments, 4096)
        if call.function.name == "todo_write":
            return TODO_ACTION.validate_python(value)
        return SUBMISSION.validate_python(value)

    def apply(
        self, action: ParsedAction, step_index: int, *, counted: bool = False
    ) -> ActionOutcome:
        if not counted:
            self.budget.start_tool()
        if isinstance(action, ChannelClaim | ProductClaim):
            return self._submit(action)
        todo_id = None if isinstance(action, ReplaceTodo) else action.todo_id
        if action.base_version != self.plan.version:
            return ActionOutcome(action.op, "stale_plan_version", todo_id=todo_id)
        try:
            if isinstance(action, ReplaceTodo):
                if self.preset_periods and any(
                    (item.period, item.compare_to) != self.preset_periods for item in action.items
                ):
                    raise TodoRejected("todo_preset_period_mismatch")
                self.plan.replace(action, step_index)
            elif isinstance(action, SelectTodo):
                self.plan.ready(action.todo_id)
                self.plan.selected = action.todo_id
                self.plan.active = action.todo_id
            elif isinstance(action, SkipTodo):
                self.plan.skip(action)
            else:
                item = self.plan.ready(action.todo_id)
                evidence = self.verifier.by_id.get(action.query_id)
                if evidence is None:
                    raise TodoRejected("evidence_not_found")
                if not self.plan.matches(item, evidence.result.params, self._parent_channel(item)):
                    raise TodoRejected("todo_query_mismatch")
                next_id = action.select_todo_id
                if next_id is not None:
                    self.plan.ready(next_id, after=item.id)
                self.plan.status[item.id] = "verified"
                self.plan.verified[item.id] = evidence.id
                if next_id is not None or self.plan.selected == item.id:
                    self.plan.selected = next_id
                if next_id is not None or self.plan.active == item.id:
                    self.plan.active = next_id
        except TodoRejected as error:
            return ActionOutcome(action.op, error.code, todo_id=todo_id)
        return ActionOutcome(
            action.op, "ok", ok=True, progress=isinstance(action, CompleteTodo), todo_id=todo_id
        )

    def _submit(self, action: ChannelClaim | ProductClaim) -> ActionOutcome:
        try:
            required = [item for item in self.plan.items.values() if not item.optional]
            if any(item.id not in self.plan.verified for item in required):
                raise VerificationFailure("run", "rule", "required_todo_pending")
            if isinstance(action, ChannelClaim) and any(
                item.goal == "product_breakdown" for item in required
            ):
                raise VerificationFailure("run", "rule", "product_claim_required")
            result = self.verifier.submit(action)
        except VerificationFailure as error:
            return ActionOutcome("submit", error.code, failure=error)
        return ActionOutcome("submit", "verified", ok=True, submission=result)

    def _parent_channel(self, item: TodoDefinition) -> str | None:
        if item.channel_from is None:
            return None
        parent = self.verifier.by_id.get(self.plan.verified.get(item.channel_from, ""))
        return parent.ranked[0].code if parent else None

    def admit_query(self, prepared: PreparedRetailCall) -> str | None:
        if prepared.safe_error is not None or prepared.params is None:
            raise TodoRejected(prepared.safe_error or "invalid_parameters")
        if self.require_plan and not self.plan.version:
            raise TodoRejected("plan_required")
        selected = self.plan.selected
        if self.plan.version:
            if selected is None:
                raise TodoRejected("todo_selection_required")
            item = self.plan.ready(selected)
            if not self.plan.matches(item, prepared.params, self._parent_channel(item)):
                raise TodoRejected("todo_query_mismatch")
        self.stop.require_query(query_key(prepared.params))
        return selected

    def start_query(self, prepared: PreparedRetailCall, *, counted: bool = False) -> None:
        assert prepared.params is not None
        if not counted:
            self.budget.start_tool()
        self.stop.start_query(query_key(prepared.params))

    def observe_query(
        self,
        prepared: PreparedRetailCall,
        outcome: RetailQueryResult,
        step: str,
        todo_id: str | None,
    ) -> ActionOutcome:
        if todo_id is not None:
            self.plan.selected = None
        if outcome.error_code == "retail_query_timeout":
            raise AutonomyStopped("execution_timeout")
        try:
            evidence, fresh = self.verifier.observe(prepared, outcome, step)
        except VerificationFailure as error:
            if todo_id is not None:
                self.plan.status[todo_id] = "failed"
                self.plan.active = None
            if error.code in {"empty", "missing_period_data"}:
                self.missing_data = True
                if prepared.params is not None:
                    self.empty_queries.add(query_key(prepared.params))
            return ActionOutcome("retail", error.code, failure=error, todo_id=todo_id)
        completion = (
            {
                "op": "complete",
                "baseVersion": self.plan.version,
                "todoId": todo_id,
                "queryId": evidence.id,
            }
            if todo_id is not None
            else None
        )
        return ActionOutcome(
            "retail",
            "query_verified",
            ok=True,
            progress=fresh,
            observation=retail_observation(
                outcome, query_id=evidence.id, todo_completion=completion
            ),
            todo_id=todo_id,
        )

    def observation(self, outcome: ActionOutcome) -> str:
        if outcome.observation is not None:
            return outcome.observation
        value = {
            "status": "ok" if outcome.ok else "error",
            "code": outcome.code,
            "planVersion": self.plan.version,
            "selectedTodoId": self.plan.selected,
            "items": [item.model_dump(by_alias=True) for item in self.plan.projection()],
            "queryIds": list(self.verifier.by_id),
        }
        if outcome.failure:
            value["verification"] = {
                "level": outcome.failure.level,
                "layer": outcome.failure.layer,
            }
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    def action_event(self, step_id: str, index: int, outcome: ActionOutcome) -> StreamExtension:
        return extension(
            "action",
            RunAutonomyAction(
                stepId=step_id,
                actionIndex=index,
                action=outcome.kind,
                code=outcome.code,
                todoId=outcome.todo_id,
                level=outcome.failure.level if outcome.failure else None,
                layer=outcome.failure.layer if outcome.failure else None,
                planVersion=self.plan.version,
                selectedTodoId=self.plan.active,
                items=self.plan.projection(),
            ),
        )

    def ordinary_answer(self, text: str, *, scene_id: str, tools_enabled: bool) -> str:
        if self.plan.version:
            raise AutonomyStopped("unverified_answer")
        marker = text.strip()
        if marker == "OUT_OF_SCOPE" and scene_id == "SC-39":
            return "我可以协助分析零售经营数据。你可以提供想比较的时段和指标。"
        if marker == "RETAIL_UNAVAILABLE" and not tools_enabled:
            return "当前工作区无法执行零售查询，请确认数据连接和模型工具能力。"
        if marker == "NEED_PERIOD" and not self.verifier.by_id and self.preset_periods is None:
            return "请提供要比较的两个日期范围，我会按相同口径核对实付金额。"
        if marker == "NO_DATA" and self.missing_data and not self.verifier.by_id:
            return "本次查询缺少所需时段的数据，暂时无法给出对比结论。"
        raise AutonomyStopped("unverified_answer")

    def result_event(self, result: RunResult, reason: str | None) -> StreamExtension:
        budget = self.budget.snapshot()
        status = result.status
        if result.status == "failed":
            reason = reason or result.error_code
            if reason in BUDGET_REASONS:
                status = "budget_exhausted"
            elif reason in HUMAN_REASONS:
                status = "human_required"
        elif result.status == "canceled":
            reason = result.reason
        else:
            reason = status
        return extension(
            "result",
            RunAutonomyResult(
                outcome=status,
                reason=reason,
                planVersion=self.plan.version,
                firstPlanStep=self.plan.first_step,
                budget=budget,
                partial=self.verifier.partial()
                if status in {"failed", "budget_exhausted", "human_required"}
                else [],
            ),
        )


def parse_failure(name: str) -> ActionOutcome:
    code = "invalid_parameters"
    if name == "submit_analysis":
        failure = VerificationFailure("run", "schema", code)
        return ActionOutcome("submit", code, failure=failure)
    return ActionOutcome("unknown", code)
