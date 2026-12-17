"""Todo definitions and progress owned by one analysis Run."""

from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, model_validator

from compass_agent.schemas import (
    RUN_STREAM_LIMITS,
    ChannelRunParams,
    ProductRunParams,
    RunContractModel,
    RunPeriod,
    RunTodoId,
    RunTodoItem,
    RunUUID,
    ToolDefinition,
    ToolFunction,
)
from compass_agent.tools.builtin.retail.handler import validate_period

type SkipReason = Literal["out_of_scope", "duplicate_optional"]
type TodoStatus = Literal["pending", "failed", "verified", "skipped"]


class TodoDefinition(RunContractModel):
    id: RunTodoId
    goal: Literal["channel_summary", "product_breakdown"]
    depends_on: list[RunTodoId] = Field(alias="dependsOn", max_length=5)
    optional: bool
    period: RunPeriod
    compare_to: RunPeriod = Field(alias="compareTo")
    channel_code: str | None = Field(
        default=None, alias="channelCode", pattern=r"^[A-Z0-9_]{1,24}$"
    )
    channel_from: RunTodoId | None = Field(default=None, alias="channelFrom")

    @model_validator(mode="after")
    def valid_target(self):
        validate_period(self.period.start, self.period.end)
        validate_period(self.compare_to.start, self.compare_to.end)
        if self.goal == "product_breakdown":
            if (self.channel_code is None) == (self.channel_from is None):
                raise ValueError("product requires one channel reference")
        elif self.channel_code is not None or self.channel_from is not None:
            raise ValueError("channel summary cannot target a channel")
        return self


class TodoAction(RunContractModel):
    base_version: int = Field(
        alias="baseVersion", ge=0, le=RUN_STREAM_LIMITS["steps"] * RUN_STREAM_LIMITS["toolsPerStep"]
    )


class ReplaceTodo(TodoAction):
    op: Literal["replace"]
    items: list[TodoDefinition] = Field(min_length=1, max_length=6)
    select_todo_id: RunTodoId | None = Field(default=None, alias="selectTodoId")


class SelectTodo(TodoAction):
    op: Literal["select"]
    todo_id: RunTodoId = Field(alias="todoId")


class CompleteTodo(TodoAction):
    op: Literal["complete"]
    todo_id: RunTodoId = Field(alias="todoId")
    query_id: RunUUID = Field(alias="queryId")
    select_todo_id: RunTodoId | None = Field(default=None, alias="selectTodoId")


class SkipTodo(TodoAction):
    op: Literal["skip"]
    todo_id: RunTodoId = Field(alias="todoId")
    reason: SkipReason


TODO_ACTION = TypeAdapter(
    Annotated[ReplaceTodo | SelectTodo | CompleteTodo | SkipTodo, Field(discriminator="op")]
)


def todo_tool() -> ToolDefinition:
    schema = TODO_ACTION.json_schema(by_alias=True)
    return ToolDefinition(
        function=ToolFunction(
            name="todo_write",
            description="登记、选择、完成或跳过经营分析事项，提交当前 baseVersion。",
            parameters={"type": "object", **schema},
        )
    )


class TodoRejected(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class ExecutionPlan:
    def __init__(self) -> None:
        self.version = 0
        self.first_step: int | None = None
        self.items: dict[str, TodoDefinition] = {}
        self.status: dict[str, TodoStatus] = {}
        self.skips: dict[str, SkipReason] = {}
        self.verified: dict[str, str] = {}
        self.retired: set[str] = set()
        self.selected: str | None = None
        self.active: str | None = None

    def replace(self, action: ReplaceTodo, index: int) -> None:
        proposed = {item.id: item for item in action.items}
        if (
            len(proposed) != len(action.items)
            or self.retired.intersection(proposed)
            or all(item.optional for item in proposed.values())
        ):
            raise TodoRejected("invalid_plan")
        for key, status in self.status.items():
            if status in {"verified", "skipped"} and proposed.get(key) != self.items[key]:
                raise TodoRejected("invalid_transition")
        for item in proposed.values():
            dependencies = set(item.depends_on)
            if (
                len(dependencies) != len(item.depends_on)
                or not dependencies.issubset(proposed)
                or dependencies.intersection(self.skips)
            ):
                raise TodoRejected("invalid_dependency")
            if item.channel_from is not None:
                parent = proposed.get(item.channel_from)
                if (
                    item.channel_from not in dependencies
                    or parent is None
                    or parent.goal != "channel_summary"
                    or (parent.period, parent.compare_to) != (item.period, item.compare_to)
                ):
                    raise TodoRejected("invalid_dependency")
        remaining = set(proposed)
        while remaining:
            ready = {
                key for key in remaining if not remaining.intersection(proposed[key].depends_on)
            }
            if not ready:
                raise TodoRejected("invalid_dependency")
            remaining.difference_update(ready)
        next_id = action.select_todo_id
        if next_id is not None:
            item = proposed.get(next_id)
            if item is None or next_id in self.verified or next_id in self.skips:
                raise TodoRejected("invalid_transition")
            self._check_dependencies(item)
        if list(self.items.values()) == action.items:
            if next_id is not None:
                self.selected = self.active = next_id
            return
        self.retired.update(set(self.items) - set(proposed))
        self.status = {
            key: self.status[key] if self.items.get(key) == item else "pending"
            for key, item in proposed.items()
        }
        self.items = proposed
        self.selected = self.active = next_id
        self.version += 1
        if self.first_step is None:
            self.first_step = index

    def actionable(self, key: str) -> TodoDefinition:
        item = self.items.get(key)
        if item is None or self.status[key] not in {"pending", "failed"}:
            raise TodoRejected("invalid_transition")
        return item

    def _check_dependencies(self, item: TodoDefinition, *, after: str | None = None) -> None:
        if any(
            dependency != after and dependency not in self.verified
            for dependency in item.depends_on
        ):
            raise TodoRejected("dependency_unmet")

    def ready(self, key: str, *, after: str | None = None) -> TodoDefinition:
        if key == after:
            raise TodoRejected("invalid_transition")
        item = self.actionable(key)
        self._check_dependencies(item, after=after)
        return item

    def matches(
        self,
        item: TodoDefinition,
        params: ChannelRunParams | ProductRunParams,
        upstream_channel: str | None,
    ) -> bool:
        if (item.period, item.compare_to) != (params.period, params.compare_to):
            return False
        if item.goal == "channel_summary":
            return isinstance(params, ChannelRunParams)
        return isinstance(params, ProductRunParams) and params.channel_code == (
            item.channel_code or upstream_channel
        )

    def skip(self, action: SkipTodo) -> None:
        item = self.actionable(action.todo_id)
        if not item.optional or any(item.id in other.depends_on for other in self.items.values()):
            raise TodoRejected("invalid_transition")
        self.status[item.id] = "skipped"
        self.skips[item.id] = action.reason
        if self.selected == item.id:
            self.selected = None
        if self.active == item.id:
            self.active = None

    def projection(self) -> list[RunTodoItem]:
        return [
            RunTodoItem(
                id=item.id,
                goal=item.goal,
                status=self.status[item.id],
                dependsOn=item.depends_on,
                optional=item.optional,
                period=item.period,
                compareTo=item.compare_to,
                channelCode=item.channel_code,
                reason=self.skips.get(item.id),
            )
            for item in self.items.values()
        ]
