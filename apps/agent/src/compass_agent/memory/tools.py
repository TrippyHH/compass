"""运行时工具共享协议。只使用当前轮原始问题授权显式写入。"""

import re
from uuid import UUID

from jsonschema import Draft202012Validator

from compass_agent.memory.client import MemoryUnavailable
from compass_agent.schemas import ToolDefinition, ToolFunction
from compass_agent.tools.contracts import (
    ExecutionReceipt,
    InProcessBinding,
    RegisteredTool,
    ToolPolicy,
    ToolRejected,
)
from compass_agent.tools.registry import bounded_payload, parse_arguments

AS_OF = {
    "type": "string",
    "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
    "description": "仅在明确回溯历史时指定 YYYY-MM-DD，按 UTC 零点查询",
}
TYPES = [
    "user_preference",
    "business_exception",
    "action_tracking",
    "decision_trace",
    "analytical_heuristic",
    "entity_alias",
]
SAVE = re.compile(
    r"记住|记下|记一下|帮我记|保存.{0,8}记忆|加入记忆|以后.{0,6}(?:请|都)|\bremember\b", re.I
)
FORGET = re.compile(r"忘掉|忘记|遗忘|(?:删掉|删除|清除|移除).{0,20}(?:记忆|偏好)|\bforget\b", re.I)
NEGATIVE = re.compile(
    r"(?:别|不要|不用|无需|不能|禁止|不必).{0,4}(?:记|保存|忘|删|清除|移除)|"
    r"\b(?:don't|do not|never)\b",
    re.I,
)


async def execute(name, client, ctx, args):
    if name == "memory_save":
        from compass_agent.execution_context import current_execution

        # 回放时也使用首次受理时间。来源和时间由日志提供，模型无权构造。
        journal = current_execution.get()
        origin = {}
        if journal and journal.run_id == ctx.run_id:
            origin = {
                "source_session_id": str(journal.session_id),
                "reference_time": journal.accepted_at.isoformat(),
            }
        item = await client.save(ctx.run_id, **origin, **args)
        operation = item.get("operation", "ADD")
        return {
            "saved": operation != "NOOP",
            "operation": operation,
            "version": item.get("version", 1),
            "superseded_id": item.get("superseded_id"),
            "rejected_reason": item.get("rejected_reason"),
            "memory_id": str(UUID(item["id"])),
            "valid_to": item.get("valid_to") or "",
        }
    if name in {"memory_search", "memory_get"} and getattr(client, "version", 1) == 2:
        return await client.retrieve(ctx.call_id, **args)
    if name == "memory_search":
        matches = (await client.search(**args))["items"]
        return {
            "items": [
                {
                    "id": item["id"],
                    "content": item["content"],
                    "memory_type": item["memory_type"],
                    "valid_to": item.get("valid_to") or "",
                }
                for item in matches
            ]
        }
    identifier = args.get("memory_id")
    if not identifier:
        # 必须与普通召回分开。最多取两条即可识别歧义，避免“最近一条”被误删。
        query = args["query"].strip()
        choices = (await client.search(query, limit=2, for_forget=True))["items"]
        if len(choices) > 1:
            raise ToolRejected("ambiguous")
        if not choices or query.casefold() not in choices[0]["content"].casefold():
            return {"deleted_count": 0, "deleted_ids": []}
        identifier = choices[0]["id"]
    result = await client.forget(identifier)
    # 真删可能同时清除前序版本和派生摘要。旧版服务只返回删除标志。
    ids = result.get("deleted_ids", [identifier]) if result.get("deleted") is True else []
    return {"deleted_count": len(ids), "deleted_ids": ids, "restored_id": result.get("restored_id")}


def build(name, description, properties, required, client, question):
    params = {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }
    definition = ToolDefinition(
        function=ToolFunction(name=name, description=description, parameters=params)
    )
    validator = Draft202012Validator(params)
    writing = name not in {"memory_search", "memory_get"}

    def parse(raw):
        args = parse_arguments(raw)
        if not isinstance(args, dict) or not validator.is_valid(args):
            raise ToolRejected("invalid_parameters")
        if name == "memory_get":
            try:
                UUID(args["memory_id"])
            except ValueError:
                raise ToolRejected("invalid_parameters") from None
        if name == "memory_forget":
            if bool(args.get("memory_id")) == bool(args.get("query", "").strip()):
                raise ToolRejected("invalid_parameters")
            if identifier := args.get("memory_id"):
                try:
                    UUID(identifier)
                except ValueError:
                    raise ToolRejected("invalid_parameters") from None
        return args

    def authorize(args, ctx):
        ctx.require_running()
        from compass_agent.memory.client import MemoryClientScope

        if ctx.caller != "model" or MemoryClientScope.from_context(ctx.trusted) != client.scope:
            raise ToolRejected("permission_denied")
        if writing:
            if args.get("scope_level", "user") != "user":
                raise ToolRejected("permission_denied")
            rule = SAVE if name == "memory_save" else FORGET
            if not rule.search(question) or NEGATIVE.search(question):
                raise ToolRejected("permission_denied")
            if name == "memory_forget" and args.get("query"):
                # 弱召回不能扩大用户实际指定的删除范围。
                if args["query"].strip().casefold() not in question.casefold():
                    raise ToolRejected("permission_denied")
            from compass_agent.execution_context import current_execution

            if getattr(current_execution.get(), "memory_response_mode", None) in {
                "refuse",
                "handoff",
            }:
                raise ToolRejected("permission_denied")

    async def invoke(args, ctx):
        try:
            payload = await execute(name, client, ctx, args)
        # 调用已进入持久执行日志。返回失败回执才能完成本次尝试，避免恢复时误判为未知副作用。
        except ToolRejected as error:
            return ExecutionReceipt(ctx.call_id, "rejected", "not_started", reason_code=error.code)
        except (MemoryUnavailable, TypeError, ValueError, KeyError, AttributeError):
            return ExecutionReceipt(
                ctx.call_id, "error", "confirmed", reason_code="memory_unavailable"
            )
        return ExecutionReceipt(ctx.call_id, "ok", "confirmed", payload)

    return RegisteredTool(
        name,
        definition,
        ToolPolicy("local_artifact" if writing else "read_only"),
        InProcessBinding(invoke),
        parse,
        authorize,
        bounded_payload,
        parallel_safe=not writing,
    )
