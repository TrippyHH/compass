"""Run 内 Todo 计划：版本、依赖与状态转换。

模型只通过 `todo_write` 提交动作；这里负责结构校验和确定性转换。被拒绝的
更新不修改当前计划，调用方保留上一个有效版本并把错误回填给模型。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal

from compass_agent.schemas import PlanItemView, PlanView

TODO_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
MAX_ITEMS = 12
MAX_TITLE = 200
MAX_REASON = 400
MAX_DEPENDS = 8
HISTORY_LIMIT = 8

TodoStatus = Literal["pending", "in_progress", "completed", "skipped", "failed"]
PlanAction = Literal["replace", "select", "complete", "skip"]
TERMINAL: frozenset[str] = frozenset({"completed", "skipped"})
DEPENDENCY_SATISFIED: frozenset[str] = frozenset({"completed", "skipped"})


class PlanError(Exception):
    """`todo_write` 参数不可解析或结构不合法。"""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class TodoItem:
    id: str
    title: str
    depends_on: tuple[str, ...] = ()
    status: TodoStatus = "pending"
    reason: str | None = None
    selected_step: int | None = None
    completed_step: int | None = None


@dataclass(frozen=True, slots=True)
class PlanSnapshot:
    version: int
    items: tuple[TodoItem, ...]
    active_id: str | None


@dataclass(frozen=True, slots=True)
class TodoRequest:
    action: PlanAction
    expected_version: int
    items: tuple[tuple[str, str, tuple[str, ...]], ...] = ()
    todo_id: str | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class PlanOutcome:
    accepted: bool
    version: int
    error_code: str | None = None
    message: str = ""
    structural: bool = False

    @classmethod
    def ok(cls, version: int, *, structural: bool = True) -> PlanOutcome:
        return cls(accepted=True, version=version, structural=structural)

    @classmethod
    def rejected(cls, code: str, message: str) -> PlanOutcome:
        return cls(accepted=False, version=0, error_code=code, message=message)


def parse_todo_request(arguments: str) -> TodoRequest:
    """把模型 JSON 参数解析为受控动作；类型错误统一为 `plan_schema`。"""

    try:
        raw = json.loads(arguments or "{}")
    except ValueError as exc:
        raise PlanError("plan_schema", "计划参数不是有效 JSON。") from exc
    if not isinstance(raw, dict):
        raise PlanError("plan_schema", "计划参数必须是对象。")
    action = raw.get("action")
    if action not in {"replace", "select", "complete", "skip"}:
        raise PlanError("plan_schema", "action 只支持 replace/select/complete/skip。")
    expected = raw.get("expectedVersion")
    if not isinstance(expected, int) or isinstance(expected, bool) or expected < 0:
        raise PlanError("plan_schema", "expectedVersion 需要非负整数。")
    items_raw = raw.get("items")
    items: list[tuple[str, str, tuple[str, ...]]] = []
    if items_raw is not None:
        if not isinstance(items_raw, list):
            raise PlanError("plan_schema", "items 必须是数组。")
        for entry in items_raw:
            if not isinstance(entry, dict):
                raise PlanError("plan_schema", "每个计划事项必须是对象。")
            item_id = entry.get("id")
            title = entry.get("title")
            depends = entry.get("dependsOn", [])
            if not isinstance(item_id, str) or not TODO_ID.match(item_id):
                raise PlanError("plan_schema", "事项 id 需要字母开头，最多 32 个字符。")
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= MAX_TITLE:
                raise PlanError("plan_schema", "事项标题需要 1～200 字。")
            if not isinstance(depends, list) or not all(isinstance(dep, str) for dep in depends):
                raise PlanError("plan_schema", "dependsOn 必须是字符串数组。")
            if len(depends) > MAX_DEPENDS:
                raise PlanError("plan_schema", "单个事项最多 8 个依赖。")
            items.append((item_id, title.strip(), tuple(depends)))
    todo_id = raw.get("todoId")
    if todo_id is not None and (not isinstance(todo_id, str) or not TODO_ID.match(todo_id)):
        raise PlanError("plan_schema", "todoId 格式不正确。")
    reason = raw.get("reason")
    if reason is not None and (not isinstance(reason, str) or len(reason) > MAX_REASON):
        raise PlanError("plan_schema", "reason 最多 400 字。")
    return TodoRequest(
        action=action,  # type: ignore[arg-type]
        expected_version=expected,
        items=tuple(items),
        todo_id=todo_id,
        reason=reason,
    )


class ExecutionPlan:
    """当前 Run 的计划；接受的动作返回新对象，拒绝时返回原对象。"""

    def __init__(self) -> None:
        self.version = 0
        self.items: tuple[TodoItem, ...] = ()
        self.active_id: str | None = None
        self._history: list[PlanSnapshot] = []

    @property
    def has_plan(self) -> bool:
        return self.version > 0

    def status_of(self, todo_id: str) -> TodoStatus | None:
        for item in self.items:
            if item.id == todo_id:
                return item.status
        return None

    def item(self, todo_id: str | None) -> TodoItem | None:
        return next((item for item in self.items if item.id == todo_id), None)

    def view(self) -> PlanView:
        return PlanView(
            version=self.version,
            active_id=self.active_id,
            items=[
                PlanItemView(
                    id=item.id,
                    title=item.title,
                    status=item.status,
                    depends_on=list(item.depends_on),
                    reason=item.reason,
                )
                for item in self.items
            ],
            total=len(self.items),
            completed=sum(1 for item in self.items if item.status in TERMINAL),
        )

    def clone(self) -> ExecutionPlan:
        copy = ExecutionPlan()
        copy.version = self.version
        copy.items = self.items
        copy.active_id = self.active_id
        copy._history = list(self._history)
        return copy

    @classmethod
    def restore(cls, current: PlanSnapshot, history: list[PlanSnapshot]) -> ExecutionPlan:
        plan = cls()
        plan.version = current.version
        plan.items = current.items
        plan.active_id = current.active_id
        plan._history = list(history[-HISTORY_LIMIT:])
        return plan

    def history(self) -> list[PlanSnapshot]:
        return list(self._history)

    def apply(self, request: TodoRequest, *, step: int) -> tuple[ExecutionPlan, PlanOutcome]:
        if request.expected_version != self.version:
            return self, PlanOutcome.rejected(
                "plan_version_conflict",
                f"计划版本已变为 {self.version}，请读取当前计划后重试。",
            )
        if request.action == "replace":
            return self._replace(request)
        target = self.item(request.todo_id)
        if target is None:
            return self, PlanOutcome.rejected("unknown_todo", "计划中没有该事项。")
        if request.action == "select":
            return self._select(target, step)
        if request.action == "complete":
            return self._complete(target, step, request.reason)
        return self._skip(target, request.reason)

    # -- replace ---------------------------------------------------------

    def _replace(self, request: TodoRequest) -> tuple[ExecutionPlan, PlanOutcome]:
        if not 1 <= len(request.items) <= MAX_ITEMS:
            return self, PlanOutcome.rejected("plan_schema", "计划需要 1～12 个事项。")
        ids = [entry[0] for entry in request.items]
        if len(set(ids)) != len(ids):
            return self, PlanOutcome.rejected("duplicate_todo", "计划事项 id 不能重复。")
        known = set(ids)
        for item_id, _title, depends in request.items:
            if item_id in depends:
                return self, PlanOutcome.rejected("plan_cycle", "事项不能依赖自身。")
            missing = [dep for dep in depends if dep not in known]
            if missing:
                return self, PlanOutcome.rejected(
                    "unknown_dependency", f"{item_id} 依赖不存在的事项：{', '.join(missing)}。"
                )
        cycle = _find_cycle({entry[0]: entry[2] for entry in request.items})
        if cycle is not None:
            return self, PlanOutcome.rejected(
                "plan_cycle", f"计划依赖存在环：{' → '.join(cycle)}。"
            )
        locked = [
            item.id for item in self.items if item.status in TERMINAL and item.id not in known
        ]
        if locked:
            return self, PlanOutcome.rejected(
                "plan_item_locked",
                f"已完成或跳过的事项不能从计划中移除：{', '.join(locked)}。",
            )

        previous = {item.id: item for item in self.items}
        items: list[TodoItem] = []
        for item_id, title, depends in request.items:
            old = previous.get(item_id)
            if old is not None and old.status in TERMINAL:
                items.append(
                    TodoItem(
                        id=item_id,
                        title=title,
                        depends_on=depends,
                        status=old.status,
                        reason=old.reason,
                        selected_step=old.selected_step,
                        completed_step=old.completed_step,
                    )
                )
            else:
                items.append(TodoItem(id=item_id, title=title, depends_on=depends))
        active = next((item for item in items if item.status == "in_progress"), None)
        structural = _structural_change(self.items, tuple(items))
        next_plan = self._next(tuple(items), active.id if active else None)
        return next_plan, PlanOutcome.ok(next_plan.version, structural=structural)

    # -- transitions -----------------------------------------------------

    def _select(self, target: TodoItem, step: int) -> tuple[ExecutionPlan, PlanOutcome]:
        if target.status in TERMINAL or target.status == "failed":
            return self, PlanOutcome.rejected(
                "todo_terminal", "已完成、跳过或失败的事项不能再次选择。"
            )
        unmet = [
            dep for dep in target.depends_on if self.status_of(dep) not in DEPENDENCY_SATISFIED
        ]
        if unmet:
            return self, PlanOutcome.rejected(
                "dependency_unmet", f"{target.id} 依赖未完成：{', '.join(unmet)}。"
            )
        items = tuple(
            TodoItem(
                id=item.id,
                title=item.title,
                depends_on=item.depends_on,
                status="in_progress" if item.id == target.id else _reset_active(item),
                reason=item.reason,
                selected_step=step if item.id == target.id else item.selected_step,
                completed_step=item.completed_step,
            )
            for item in self.items
        )
        next_plan = self._next(items, target.id)
        return next_plan, PlanOutcome.ok(next_plan.version)

    def _complete(
        self, target: TodoItem, step: int, reason: str | None
    ) -> tuple[ExecutionPlan, PlanOutcome]:
        if self.active_id != target.id or target.status != "in_progress":
            return self, PlanOutcome.rejected("todo_not_active", "只能完成当前选中并执行中的事项。")
        items = tuple(
            TodoItem(
                id=item.id,
                title=item.title,
                depends_on=item.depends_on,
                status="completed" if item.id == target.id else item.status,
                reason=reason or item.reason,
                selected_step=item.selected_step,
                completed_step=step if item.id == target.id else item.completed_step,
            )
            for item in self.items
        )
        next_plan = self._next(items, None)
        return next_plan, PlanOutcome.ok(next_plan.version)

    def _skip(self, target: TodoItem, reason: str | None) -> tuple[ExecutionPlan, PlanOutcome]:
        if not reason or not reason.strip():
            return self, PlanOutcome.rejected("invalid_reason", "跳过事项需要填写原因。")
        if target.status in TERMINAL:
            return self, PlanOutcome.rejected("todo_terminal", "该事项已结束。")
        unmet = [
            dep for dep in target.depends_on if self.status_of(dep) not in DEPENDENCY_SATISFIED
        ]
        if unmet:
            return self, PlanOutcome.rejected(
                "dependency_unmet", f"{target.id} 依赖未完成：{', '.join(unmet)}。"
            )
        items = tuple(
            TodoItem(
                id=item.id,
                title=item.title,
                depends_on=item.depends_on,
                status="skipped" if item.id == target.id else item.status,
                reason=reason.strip() if item.id == target.id else item.reason,
                selected_step=item.selected_step,
                completed_step=item.completed_step,
            )
            for item in self.items
        )
        active = self.active_id if self.active_id != target.id else None
        next_plan = self._next(items, active)
        return next_plan, PlanOutcome.ok(next_plan.version)

    def _next(self, items: tuple[TodoItem, ...], active_id: str | None) -> ExecutionPlan:
        next_plan = ExecutionPlan()
        next_plan.version = self.version + 1
        next_plan.items = items
        next_plan.active_id = active_id
        next_plan._history = (self._history + [self.snapshot()])[-HISTORY_LIMIT:]
        return next_plan

    def snapshot(self) -> PlanSnapshot:
        return PlanSnapshot(version=self.version, items=self.items, active_id=self.active_id)


def _reset_active(item: TodoItem) -> TodoStatus:
    return "pending" if item.status == "in_progress" else item.status


def _structural_change(old: tuple[TodoItem, ...], new: tuple[TodoItem, ...]) -> bool:
    before = {(item.id, item.status, item.depends_on) for item in old}
    after = {(item.id, item.status, item.depends_on) for item in new}
    return before != after


def _find_cycle(graph: dict[str, tuple[str, ...]]) -> list[str] | None:
    """三色 DFS；返回任意环的节点序列，便于回填可读原因。"""

    white, grey, black = 0, 1, 2
    color = {node: white for node in graph}
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        color[node] = grey
        stack.append(node)
        for dep in graph.get(node, ()):
            if color.get(dep) == grey:
                start = stack.index(dep)
                return stack[start:] + [dep]
            if color.get(dep) == white:
                found = visit(dep)
                if found is not None:
                    return found
        stack.pop()
        color[node] = black
        return None

    for node in graph:
        if color[node] == white:
            found = visit(node)
            if found is not None:
                return found
    return None


__all__ = [
    "ExecutionPlan",
    "PlanError",
    "PlanOutcome",
    "PlanSnapshot",
    "TodoItem",
    "TodoRequest",
    "parse_todo_request",
]
