"""Registration and durable receipts for the model-facing memory operations."""

import json
from collections.abc import Awaitable, Callable

from pydantic import BaseModel, ConfigDict

from compass_agent.execution_context import current_execution, execution_path, recorded
from compass_agent.memory.client import MemoryServiceClient, MemoryServiceError
from compass_agent.prompt_assets import prompt_text, tool_text
from compass_agent.schemas import ToolDefinition, ToolFunction
from compass_agent.tools.catalog_contracts import ToolSpec
from compass_agent.tools.contracts import (
    ExecutionReceipt,
    InProcessBinding,
    RegisteredTool,
    ToolExecutionContext,
    ToolGovernance,
    ToolPolicy,
)
from compass_agent.tools.errors import ActionableToolError, ActionableToolRejected
from compass_agent.tools.registry import bounded_payload, parse_arguments
from compass_agent.tools.schema_compact import compact_json_schema


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


def memory_tool(
    name: str,
    arguments: type[Arguments],
    operation: Callable[[MemoryServiceClient, dict, ToolExecutionContext], Awaitable[dict]],
    *,
    writes: bool,
    prepare_approval=None,
) -> ToolSpec:
    schema = compact_json_schema(arguments.model_json_schema())
    policy = ToolPolicy("local_artifact" if writes else "read_only")

    def definition(_catalog):
        parameters = schema
        if _catalog.memory is not None and name in {"memory_save", "memory_search"}:
            # Runs pinned before profile support keep the original six-type declaration.
            published = json.loads(prompt_text(f"tools/{name}.json"))["function"]["parameters"]
            properties = schema["properties"]
            field = "memory_types" if "memory_types" in properties else "memory_type"
            original = properties[field]
            values = original.get("items", original)
            older = [v for v in values["enum"] if v != "personal_profile"]
            slots = ["user_name", "assistant_name", "user_address"]
            before_document = [
                part for v in values["enum"] for part in (slots if v == "personal_profile" else [v])
            ]
            pinned = published["properties"].get(field, {})
            bound = pinned.get("items", pinned).get("enum")
            if bound in (older, before_document):
                narrow = values | {"enum": bound}
                parameter = original | {"items": narrow} if "items" in original else narrow
                parameters = schema | {"properties": properties | {field: parameter}}
        return ToolDefinition(
            function=ToolFunction(name=name, description=tool_text(name), parameters=parameters)
        )

    def register(catalog):
        client = catalog.memory
        assert client is not None

        def authorize(_, execution):
            execution.require_running()
            if execution.owner != client.owner:
                raise ActionableToolRejected(
                    ActionableToolError(
                        "memory_scope_denied",
                        "permission_denied",
                        "本次工具绑定属于其他用户或工作区。",
                        next_action="请从当前工作区重新发起对话。",
                    )
                )
            if writes and (
                execution.caller != "model"
                or execution.trusted.purpose != "chat"
                or execution_path.get() != "root"
                or getattr(current_execution.get(), "scheduled", False)
            ):
                raise ActionableToolRejected(
                    ActionableToolError(
                        "memory_model_required",
                        "permission_denied",
                        "用户记忆变更仅供主对话直接调用。",
                        next_action="在主对话处理用户明确的记忆请求。",
                    )
                )

        async def execute(raw, execution):
            journal = current_execution.get()
            binding = getattr(journal, "context_binding", None) or {}
            # recorded() enters a per-call scope. All calls on this branch share a limit.
            path = execution_path.get()

            async def invoke():
                try:
                    if name == "memory_search" and binding.get("memoryReadPolicy") == 1:
                        from compass_agent.memory.search_rounds import claim_search

                        await claim_search(journal, path, execution, raw)
                    result = await operation(client, raw, execution)
                except MemoryServiceError as exc:
                    if exc.status == 404 and name == "memory_get":
                        error = ActionableToolError(
                            "memory_item_unavailable",
                            "switch_tool",
                            "当前无法读取这条记忆。",
                            field="memory_id",
                            next_action="根据当前任务重新检索可见的记忆。",
                        )
                    elif exc.status in {401, 403}:
                        error = ActionableToolError(
                            "memory_permission_denied",
                            "permission_denied",
                            "当前身份无法使用记忆服务。",
                            next_action="说明权限限制并继续处理当前问题。",
                        )
                    elif exc.status in {409, 422}:
                        error = ActionableToolError(
                            "invalid_memory_item",
                            "fix_arguments",
                            "记忆参数与当前可操作的条目不匹配。",
                            next_action=(
                                "核对记忆正文和类型。档案冲突时读取最新版本，"
                                "合并修改后带当前 ID 重试。"
                            ),
                        )
                    else:
                        error = ActionableToolError(
                            "memory_unavailable",
                            "retry_transient",
                            "记忆服务暂时不可用。",
                            retryable=True,
                            next_action="继续当前任务；变更结果待确认，先查询再决定是否重试。",
                        )
                    return {
                        "status": "error",
                        "cleanup": "confirmed",
                        "reason_code": error.code,
                        "payload": error.payload(),
                    }
                except ActionableToolRejected as exc:
                    # These are settled read-only decisions. A batch-level rejection
                    # would cancel the original query racing its duplicate.
                    settled = exc.code in {"duplicate_search", "search_rounds_exhausted"}
                    return {
                        "status": "error" if settled else "rejected",
                        "cleanup": "confirmed" if settled else "not_started",
                        "reason_code": exc.code,
                        "payload": exc.error.payload(),
                    }
                return {"status": "ok", "cleanup": "confirmed", "payload": result}

            # Freeze the original response so reconstruction never repeats a completed deletion.
            receipt = await recorded(
                "tool",
                f"physical:{execution.call_id}",
                {"tool": name, "args": raw, "owner": [str(v) for v in execution.owner]},
                invoke,
                dict,
                definition={"environment": "in_process", "tool": name},
            )
            return ExecutionReceipt(execution.call_id, **receipt)

        return RegisteredTool(
            name,
            definition(catalog),
            policy,
            InProcessBinding(execute),
            parse_arguments,
            authorize,
            bounded_payload,
            parallel_safe=not writes,
            prepare_approval=prepare_approval,
        )

    return ToolSpec(
        name,
        "builtin",
        "memory",
        definition,
        lambda catalog: catalog.memory is not None,
        context_factory=register,
        bound_policy=policy,
        public_projection="status_only",
        classify_intent=writes,
        governance=ToolGovernance(
            channel="always_on" if writes else "scene_routed",
            pack="core_base" if writes else "deep_analysis_pack",
            scheduler_allowed=not writes,
            subagent_allowed=not writes,
            default_tasks=frozenset()
            if writes
            else frozenset({"data_analysis", "business_report"}),
        ),
    )
