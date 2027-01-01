"""模型只收到固定解释及已授权的候选，不透传异常或用户输入。"""

import re

from compass_agent.tools.contracts import json_bytes

ACTIONS = {
    "fix_arguments": ("参数不符合当前工具要求。", "核对字段类型和必填项，修改后重试。"),
    "permission_denied": ("当前身份或策略不允许该操作。", "停止调用，说明权限限制。"),
    "clarify_with_user": ("存在歧义或缺少必要条件。", "向用户确认口径或范围。"),
    "switch_tool": ("当前工具无法处理此请求。", "选择可用的替代工具或说明限制。"),
    "retry_transient": ("服务暂时不可用。", "在剩余预算内最多重试一次。"),
}


def feedback(name, code, *, field=None, candidates=(), actual_bytes=None):
    if not isinstance(code, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,70}", code):
        code = "invalid_parameters"
    category = "fix_arguments"
    if any(
        k in code
        for k in (
            "permission",
            "denied",
            "forbidden",
            "not_exposed",
            "revoked",
            "unauthorized",
            "stale",
            "policy",
            "scope",
        )
    ):
        category = "permission_denied"
    elif code in {"connection_required", "ambiguous", "needs_clarification", "missing_context"}:
        category = "clarify_with_user"
    elif code in {
        "unknown_tool",
        "memory_item_unavailable",
        "tool_unavailable",
        "no_binding",
        "unsupported_operation",
        "sandbox_input_limit",
        "final_answer_deferred",
    }:
        category = "switch_tool"
    elif code != "sql_relation_unavailable" and any(
        k in code for k in ("unavailable", "timeout", "rate_limited", "transient")
    ):
        category = "retry_transient"
    message, action = ACTIONS[category]
    # 服务端可能已提交但响应丢失。L32 没有业务幂等键，不能把写超时当作可重试的读取。
    if name in {"memory_save", "memory_forget"} and category == "retry_transient":
        category = "clarify_with_user"
        message = "记忆服务不可用，操作结果未确认。"
        action = "不要自动重试或声称成功，告知用户稍后先核实记忆状态。"
    if name == "database_query" and category == "fix_arguments":
        field = "sql"
        message = "检查只读 SQL 的语法、限定表名和可见列名。"
        action = "先查 information_schema.columns，再用可见字段修正 SELECT。"
    if code == "sandbox_input_limit" and actual_bytes is not None:
        message = (
            f"查询结果体积（{actual_bytes} 字节）超过 Python 沙箱单次输入上限（131072 字节）。"
            "请先通过 database_query 或 query_metric 按分析维度聚合、过滤或限制返回列后"
            "再传入新的 source_query_id。"
        )
        field = "source_query_id"
    if code == "sandbox_input_limit" and field == "code":
        category = "fix_arguments"
        message = "Python 代码超过 16384 字节上限。"
        action = "精简代码后重试，保留原有已授权查询结果。"
    if code == "final_answer_deferred":
        message = "同一批次仍有工作工具，已延期交付。"
        action = "核对本批结果后单独调用 final_answer。"
    data: dict = dict(
        status="error",
        code=code,
        category=category,
        retryable=category in {"fix_arguments", "retry_transient"},
        message=message,
        nextAction=action,
    )
    if category != "permission_denied":
        if field and re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_.]{0,63}", field):
            data["field"] = field
        choices = [c for c in candidates if isinstance(c, str) and len(c) <= 128][:8]
        while choices and len(json_bytes({**data, "candidates": choices})) > 4096:
            choices.pop()
        if choices:
            data["candidates"] = choices
    return data


def for_call(call, payload, reason, runtime):
    from jsonschema import Draft202012Validator

    from compass_agent.tools.contracts import ToolRejected
    from compass_agent.tools.parameters import PARAMETERS
    from compass_agent.tools.registry import parse_arguments

    name = call.function.name
    data = payload if isinstance(payload, dict) else {}
    code = reason or data.get("code") or "invalid_parameters"
    if name == "database_query" and code in {"column_not_found", "sql_undefined_column"}:
        return feedback(name, code, candidates=data.get("candidates", []))
    if name not in PARAMETERS:
        return feedback(name, reason or "tool_unavailable")
    try:
        args = parse_arguments(call.function.arguments)
    except ToolRejected:
        return feedback(name, code)
    if not isinstance(args, dict):
        return feedback(name, code)
    field = None
    actual = None
    schema = PARAMETERS[name]
    error = next(Draft202012Validator(schema).iter_errors(args), None)
    if error and error.validator == "required":
        field = next((k for k in error.validator_value if k not in error.instance), None)
    elif error and error.path:
        field = error.path[0]
    if code == "sandbox_input_limit" and isinstance(args, dict):
        # 代码和查询结果有独立上限。仅代码超长时，不能误导模型去重新查数。
        if isinstance(args.get("code"), str) and len(args["code"].encode()) > 16 * 1024:
            return feedback(name, code, field="code")
        source = runtime.sources.get(args.get("source_query_id"))
        if source:
            actual = len(json_bytes(source.data))
    return feedback(name, code, field=field, actual_bytes=actual)
