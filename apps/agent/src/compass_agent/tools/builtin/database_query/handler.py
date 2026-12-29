"""Per-Run database registration and authorized query-result inputs."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import cast

from compass_agent.data_connections.transport import AuthorizedDatabaseBinding
from compass_agent.schemas import (
    RUN_STREAM_LIMITS,
    RunToolError,
    ToolCall,
    ToolCallFunction,
    ToolEmptyPayload,
    ToolFailedPayload,
    ToolFinished,
    ToolStarted,
    ToolStartedPayload,
    ToolSucceededPayload,
)
from compass_agent.tools.builtin.database_query import (
    DATABASE_ACTION,
    DatabaseResult,
    ListConnections,
    ReadSql,
    SqlRejected,
    definition,
    query_database,
    resolve_bindings,
    sql_error,
)
from compass_agent.tools.contracts import (
    AuthorizedInput,
    ExecutionReceipt,
    InProcessBinding,
    RegisteredTool,
    ToolPolicy,
    ToolRejected,
    json_bytes,
)
from compass_agent.tools.registry import bounded_payload, parse_arguments


def registration(
    bindings: tuple[AuthorizedDatabaseBinding, ...],
    *,
    emit=lambda event: None,
    query=None,
    current: Callable[[], Awaitable[tuple[AuthorizedDatabaseBinding, ...]]] | None = None,
) -> RegisteredTool:
    indices: dict[object, int] = {}

    def authorize(args, context):
        DATABASE_ACTION.validate_python(args)
        if any(
            (binding.tenant_id, binding.workspace_id) != context.owner[:2] for binding in bindings
        ):
            raise ToolRejected("tool_scope_denied")

    async def execute(args, context):
        from compass_agent.execution_context import current_execution, finish_local_read

        journal = current_execution.get()
        action = DATABASE_ACTION.validate_python(args)
        # 在连接选择之前缩小候选集，防止省略 connectionId 或列出连接时越过委派范围。
        allowed = getattr(context, "allowed_connections", None)
        scoped = tuple(
            b
            for b in bindings
            if allowed is None or str(b.connection_id or b.workspace_id) in allowed
        )
        if (
            allowed is not None
            and not isinstance(action, ListConnections)
            and action.connection_id
            and action.connection_id not in allowed
        ):
            raise ToolRejected("delegation_out_of_scope")
        if isinstance(action, ListConnections):
            visible = scoped
            if getattr(journal, "search_snapshot", None):
                from compass_agent.context_runtime.source_access import record_sources

                authorized = await finish_local_read(current()) if current else ()
                visible = tuple(b for b in scoped if b in authorized)
                await finish_local_read(
                    asyncio.to_thread(
                        record_sources,
                        journal,
                        [
                            {
                                "kind": "metadata",
                                "connection": str(b.connection_id or b.workspace_id),
                                "tenant": str(b.tenant_id),
                                "workspace": str(b.workspace_id),
                                "revision": b.revision,
                                "role": b.role,
                                "columns": {},
                            }
                            for b in visible
                        ],
                    )
                )
            return ExecutionReceipt(
                context.call_id,
                "ok",
                "confirmed",
                {
                    "connections": [
                        {
                            "id": str(item.connection_id or item.workspace_id),
                            "name": item.name,
                            "engine": "postgresql",
                        }
                        for item in visible
                    ]
                },
            )
        catalog = False
        if query is None and isinstance(action, ReadSql) and not action.connection_id:
            try:
                scoped, catalog = await resolve_bindings(scoped, action, context.control)
            except SqlRejected:
                return ExecutionReceipt(
                    context.call_id, "error", "confirmed", sql_error("invalid_parameters").stored
                )
            if not scoped or (len(scoped) > 1 and not catalog):
                code = "connection_required" if scoped else "sql_relation_unavailable"
                return ExecutionReceipt(
                    context.call_id, "error", "confirmed", sql_error(code).stored
                )
        available = {str(item.connection_id or item.workspace_id): item for item in scoped}
        binding = (
            available.get(action.connection_id)
            if action.connection_id
            else (
                available.get(str(context.owner[1]))
                or (scoped[0] if len(scoped) == 1 or (catalog and scoped) else None)
            )
        )
        if binding is None:
            return ExecutionReceipt(
                context.call_id,
                "error",
                "confirmed",
                {
                    "status": "error",
                    "code": "connection_required" if scoped else "database_unavailable",
                },
            )

        async def revalidate():
            if current is None:
                return True
            fresh = await finish_local_read(current())
            return all(item in fresh for item in (scoped if catalog else (binding,)))

        if not await revalidate():
            raise ToolRejected("database_source_stale")
        call = ToolCall(
            id=context.call_id,
            function=ToolCallFunction(
                name="database_query",
                arguments=json_bytes(args).decode(),
            ),
        )
        index = indices.get(context.step_id, 0) + 1
        indices[context.step_id] = index
        common = {"stepId": str(context.step_id), "toolCallId": context.call_id, "toolIndex": index}
        emit(
            ToolStarted(
                type="tool.started",
                payload=ToolStartedPayload(
                    **common,
                    toolKind="database_query",
                    params=None,
                    inputPreview=call.function.arguments,
                ),
            )
        )
        from compass_agent.tools.result_store import index_for

        # 只有已装配回读能力的受管 Run 才能切换到流式原件协议。
        options = {"result_context": context} if query is None and index_for(context) else {}

        if query is None:
            options["detailed"] = True

        async def run_query():
            if not catalog:
                return await (query or query_database)(call, binding, context.control, **options)
            rows = []
            refs = []
            columns = ()
            truncated = False
            for i, item in enumerate(scoped):
                # 每个连接独立登记回放键，不能把 A 库的元数据复用于 B 库。
                subcall = call.model_copy(update={"id": f"{call.id}:{i}"})
                part = await query_database(subcall, item, context.control)
                if not isinstance(part, DatabaseResult) or not part.source_ref:
                    return part
                refs.append(part.source_ref)
                if part.columns:
                    columns = (*part.columns, "connection_name")
                rows.extend((*row, item.name) for row in part.rows)
                truncated |= part.truncated
            merged = DatabaseResult(
                context.call_id,
                columns,
                tuple(rows[:50]),
                truncated or len(rows) > 50,
                source_ref=refs[0],
                metadata_refs=tuple(refs),
            )
            while merged.rows and len(merged.observation().encode()) > 4096:
                merged = replace(merged, rows=merged.rows[:-1], truncated=True)
            return merged

        result = await context.control.perform(
            run_query,
            timeout_s=8,
        )
        if not isinstance(result, DatabaseResult):
            emit(
                ToolFinished(
                    type="tool.finished",
                    payload=ToolFailedPayload(
                        **common,
                        status="error",
                        errorCode=cast(RunToolError, result),
                        resultPreview=json_bytes({"status": "error", "code": result}).decode(),
                    ),
                )
            )
            return ExecutionReceipt(
                context.call_id, "error", "confirmed", {"status": "error", "code": result}
            )
        payload = json.loads(result.observation())
        from compass_agent.context_runtime.source_access import record_source

        witness = result.source_ref or {"kind": "transient"}
        if payload.get("status") == "error":
            emit(
                ToolFinished(
                    type="tool.finished",
                    payload=ToolFailedPayload(
                        **common,
                        status="error",
                        errorCode="database_query_failed",
                        resultPreview=result.observation(),
                    ),
                )
            )
            return ExecutionReceipt(context.call_id, "error", "confirmed", payload)
        if result.stored is not None:
            if context.skills and payload.get("ref") and payload.get("complete"):
                context.skills.table_sources[payload["ref"]] = AuthorizedInput(
                    context.run_id, context.owner, payload, revalidate, witness, args
                )
            # 预览只供定位，不把它登记成可用于全量计算的 Python 输入或指标回执。
            shown = len(payload["preview"])
            finished = (
                ToolSucceededPayload(
                    **common, status="ok", rowCount=shown, resultPreview=result.observation()
                )
                if shown
                else ToolEmptyPayload(
                    **common, status="empty", rowCount=0, resultPreview=result.observation()
                )
            )
            emit(ToolFinished(type="tool.finished", payload=finished))
            return ExecutionReceipt(
                context.call_id, "ok", "confirmed", payload, source_deps=(witness,)
            )
        if (
            not catalog
            and journal
            and (
                (getattr(journal, "context_binding", None) or {}).get("registry")
                or getattr(journal, "search_snapshot", None)
            )
        ):
            from compass_agent.semantic.service import remember_open

            retained = await finish_local_read(
                asyncio.to_thread(remember_open, journal, context, args, result, binding)
            )
            if retained:
                ref, witness = retained
                payload.update(
                    {
                        "calculation_mode": "open_sql",
                        "resultId": ref,
                        "sourceQueryId": ref,
                        "semantic_result_ref": ref,
                    }
                )
        if journal and getattr(journal, "context_binding", None):
            for dep in result.metadata_refs or (witness,):
                await finish_local_read(asyncio.to_thread(record_source, journal, dep))
        context.sources[payload["resultId"]] = AuthorizedInput(
            context.run_id, context.owner, payload, revalidate, result.source_ref or witness, args
        )
        # 极短的数值行可能在 2 KiB 内超过公开事件上限，仅裁剪事件中的展示副本。
        view = result
        if len(result.rows) > RUN_STREAM_LIMITS["fileRows"]:
            view = replace(result, rows=result.rows[:5], truncated=True)
        preview = view.observation(include_result_id=False)
        payload_event = (
            ToolSucceededPayload(
                **common, status="ok", rowCount=len(view.rows), resultPreview=preview
            )
            if result.rows
            else ToolEmptyPayload(**common, status="empty", rowCount=0, resultPreview=preview)
        )
        emit(ToolFinished(type="tool.finished", payload=payload_event))
        return ExecutionReceipt(
            context.call_id,
            "ok",
            "confirmed",
            payload,
            source_deps=result.metadata_refs or (witness,),
        )

    return RegisteredTool(
        "database_query",
        definition(),
        ToolPolicy(),
        InProcessBinding(execute),
        parse_arguments,
        authorize,
        bounded_payload,
        parallel_safe=True,
        connection_ids=frozenset(str(b.connection_id or b.workspace_id) for b in bindings),
    )
