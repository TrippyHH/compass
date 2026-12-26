"""同一会话按位置或游标回读已保存的工具原件。"""

import asyncio

from pydantic import Field, ValidationError, model_validator

from compass_agent.prompt_assets import tool_text
from compass_agent.schemas import RunContractModel, ToolDefinition, ToolFunction
from compass_agent.tools.catalog_contracts import ToolSpec
from compass_agent.tools.contracts import (
    ExecutionReceipt,
    InProcessBinding,
    RegisteredTool,
    ToolPolicy,
    ToolRejected,
)
from compass_agent.tools.registry import bounded_payload, parse_arguments
from compass_agent.tools.result_store import REF, index_for

NAME = "read_tool_result"


class ReadInput(RunContractModel):
    ref: str = Field(max_length=128, pattern="^" + REF.pattern + "$")
    offset: int | None = Field(default=None, ge=0)
    limit: int | None = Field(default=None, ge=1)
    cursor: str | None = Field(default=None, min_length=1, max_length=80)

    @model_validator(mode="after")
    def position(self):
        # 续页游标已包含行号和行内片段位置，不再接受第二个起点。
        if self.cursor is not None and (self.offset is not None or self.limit is not None):
            raise ValueError("cursor 与 offset、limit 互斥")
        return self


def definition(_context):
    return ToolDefinition(
        function=ToolFunction(
            name=NAME, description=tool_text(NAME), parameters=ReadInput.model_json_schema()
        )
    )


def parse(raw):
    try:
        args = parse_arguments(raw)
        from compass_agent.execution_context import current_execution

        binding = getattr(current_execution.get(), "context_binding", None) or {}
        if binding.get("answerProtocol") == 3 and isinstance(args, dict) and args.get("cursor"):
            args.pop("offset", None)
            args.pop("limit", None)
        return ReadInput.model_validate(args).model_dump(exclude_none=True)
    except ValidationError:
        raise ToolRejected("invalid_parameters") from None


async def execute(args, context):
    index = index_for(context)
    if not index:
        raise ToolRejected("result_access_denied")
    context.require_running()
    data = await asyncio.to_thread(index.read, context, args)
    context.require_running()
    return ExecutionReceipt(context.call_id, "ok", "confirmed", data)


def register(context):
    return RegisteredTool(
        NAME,
        definition(context),
        ToolPolicy(),
        InProcessBinding(execute),
        parse,
        lambda _, ctx: ctx.require_running(),
        bounded_payload,
        parallel_safe=True,
    )


SPEC = ToolSpec(
    NAME, "builtin", NAME, definition, lambda _: True, parallel_safe=True, context_factory=register
)
