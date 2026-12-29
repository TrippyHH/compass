"""只读取本轮冻结的技能，不接受任意文件系统路径。"""

from compass_agent.schemas import ToolDefinition, ToolFunction
from compass_agent.tools.contracts import (
    ExecutionReceipt,
    InProcessBinding,
    RegisteredTool,
    ToolPolicy,
    ToolRejected,
)
from compass_agent.tools.registry import bounded_payload, parse_arguments


def registration(session):
    def parse(raw):
        obj = parse_arguments(raw)
        if (
            not isinstance(obj, dict)
            or set(obj) - {"skill_id", "path"}
            or "skill_id" not in obj
            or any(not isinstance(v, str) or not 1 <= len(v) <= 160 for v in obj.values())
        ):
            raise ToolRejected("invalid_parameters")
        return obj

    async def invoke(args, context):
        return ExecutionReceipt(context.call_id, "ok", "confirmed", session.load(**args))

    definition = ToolDefinition(
        function=ToolFunction(
            name="load_skill",
            description="加载 available_skills 中的内置规程。可用 path 深读包内单份参考或模板。",
            parameters={
                "type": "object",
                "additionalProperties": False,
                "required": ["skill_id"],
                "properties": {
                    "skill_id": {"type": "string", "maxLength": 80},
                    "path": {"type": "string", "maxLength": 160},
                },
            },
        )
    )
    return RegisteredTool(
        "load_skill",
        definition,
        ToolPolicy(),
        InProcessBinding(invoke),
        parse,
        lambda args, ctx: None,
        bounded_payload,
    )
