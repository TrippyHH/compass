"""Generic task planning tool; domain adapters can supply a stricter action schema."""

from typing import Any

from pydantic import TypeAdapter

from compass_agent.prompt_assets import tool_text
from compass_agent.schemas import ToolDefinition, ToolFunction
from compass_agent.tools.builtin.todo_write.plan import (
    TODO_ACTION,
    ExecutionPlan,
    TodoDefinition,
    TodoRejected,
)
from compass_agent.tools.catalog_contracts import ToolSpec
from compass_agent.tools.contracts import ExecutionReceipt


def definition(
    adapter: TypeAdapter[Any] = TODO_ACTION,
    description=None,
):
    return ToolDefinition(
        function=ToolFunction(
            name="todo_write",
            description=description if description is not None else tool_text("todo_write"),
            parameters={"type": "object", **adapter.json_schema(by_alias=True)},
        )
    )


async def execute(plan: ExecutionPlan[TodoDefinition], args, context, index: int):
    try:
        apply_plan(plan, args, index)
    except TodoRejected as error:
        return ExecutionReceipt(
            context.call_id, "error", "confirmed", {"status": "error", "code": error.code}
        )
    return ExecutionReceipt(context.call_id, "ok", "confirmed", {"status": "ok", **plan.snapshot()})


SPEC = ToolSpec("todo_write", "builtin", "todo", lambda context: definition(), lambda context: True)


def apply_plan(plan, args, index):
    if "todos" not in args:
        plan.apply(TODO_ACTION.validate_python(args), index)
        return
    # 在副本里完成全量转换，任一步不合法都不能污染原计划。
    from copy import deepcopy

    todos = args["todos"]
    if not 1 <= len(todos) <= 6 or sum(i["status"] == "in_progress" for i in todos) > 1:
        raise TodoRejected("invalid_plan")
    draft = deepcopy(plan)
    previous = {item.goal: item for item in plan.items.values()}
    items = []
    selected = None
    for todo in todos:
        text = todo["step"].strip()
        if not 1 <= len(text) <= 200:
            raise TodoRejected("invalid_plan")
        used = set(plan.items) | plan.retired | {value["id"] for value in items}
        identifier = next(f"t{i}" for i in range(1, 1000) if f"t{i}" not in used)
        item = previous.get(text) or TodoDefinition(
            id=identifier, goal=text, optional=todo["status"] == "skipped"
        )
        if todo["status"] == "skipped" and item.id not in draft.verified:
            item = item.model_copy(update={"optional": True})
        if todo["status"] == "in_progress":
            selected = item.id
        items.append(item.model_dump(by_alias=True))
    draft.apply(
        TODO_ACTION.validate_python(dict(op="replace", items=items, baseVersion=draft.version)),
        index,
    )
    for todo, value in zip(todos, items, strict=True):
        key = value["id"]
        target = todo["status"]
        if draft.status[key] in ("verified", "skipped"):
            if target != ("done" if draft.status[key] == "verified" else "skipped"):
                raise TodoRejected("invalid_transition")
        elif target in ("done", "skipped"):
            action = dict(op="complete", todoId=key, baseVersion=draft.version)
            if target == "skipped":
                action.update(op="skip", reason="out_of_scope")
            draft.apply(TODO_ACTION.validate_python(action), index)
    if selected:
        draft.apply(
            TODO_ACTION.validate_python(
                dict(op="select", todoId=selected, baseVersion=draft.version)
            ),
            index,
        )
    else:
        draft.selected = draft.active = None
    plan.__dict__.update(draft.__dict__)
