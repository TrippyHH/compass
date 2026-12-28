"""仅为当前工作步骤已获授权的延迟池注册检索入口。"""

from compass_agent.schemas import ToolDefinition, ToolFunction
from compass_agent.tools.contracts import (
    ExecutionReceipt,
    InProcessBinding,
    RegisteredTool,
    ToolPolicy,
    ToolRejected,
)
from compass_agent.tools.registry import bounded_payload, parse_arguments


def registration(pool):
    def parse(raw):
        obj = parse_arguments(raw)
        if (
            not isinstance(obj, dict)
            or set(obj) - {"query", "max_results"}
            or "query" not in obj
            or type(obj.get("max_results", 5)) is not int
            or not 1 <= obj.get("max_results", 5) <= 10
            or not isinstance(obj["query"], str)
            or not 1 <= len(obj["query"].strip()) <= 256
        ):
            raise ToolRejected("invalid_parameters")
        return obj

    async def invoke(args, context):
        result = pool.find(args["query"].strip(), args.get("max_results", 5))
        return ExecutionReceipt(
            context.call_id, "empty" if result["status"] == "empty" else "ok", "confirmed", result
        )

    definition = ToolDefinition(
        function=ToolFunction(
            name="tool_search",
            description="按关键词或 select:服务名/工具名 检索外部工具。"
            "下一轮用返回的 toolName 调用。",
            parameters={
                "type": "object",
                "properties": {
                    "max_results": {"type": "integer", "minimum": 1, "maximum": 10},
                    "query": {"type": "string", "minLength": 1, "maxLength": 256},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        )
    )
    return RegisteredTool(
        "tool_search",
        definition,
        ToolPolicy(),
        InProcessBinding(invoke),
        parse,
        lambda args, ctx: None,
        bounded_payload,
    )
