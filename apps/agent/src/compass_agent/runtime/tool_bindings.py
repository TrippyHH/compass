"""Bind registered tools to per-Run policy, progress and model observations."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import replace
from typing import TYPE_CHECKING
from uuid import UUID, uuid5

from compass_agent.harness.autonomy import AutonomyBudget, AutonomyLimits, AutonomyStopped
from compass_agent.harness.contracts import ToolResult
from compass_agent.runtime.subagent import SubAgent
from compass_agent.runtime.workflow_tools import WorkflowTools
from compass_agent.schemas import (
    ExecutionEnvironment,
    ExecutionOrigin,
    RunArtifact,
    RunExtensionPayload,
    RunWaiting,
    StreamExtension,
    ToolDefinition,
    WorkflowAssetView,
)
from compass_agent.tools.batch import dispatch_batch
from compass_agent.tools.builtin.create_workflow import NAME as CREATE_WORKFLOW
from compass_agent.tools.builtin.sub_agent import NAME as SUB_AGENT
from compass_agent.tools.builtin.todo_write import execute as execute_todo
from compass_agent.tools.builtin.todo_write.plan import ExecutionPlan, TodoDefinition
from compass_agent.tools.catalog import registrations
from compass_agent.tools.catalog_contracts import CatalogContext
from compass_agent.tools.contracts import (
    McpBinding,
    PhaseCanceled,
    PreparedToolCall,
    ResourceUnconfirmed,
    SandboxBinding,
    ToolExecutionContext,
    ToolExecutionEvent,
    json_bytes,
)
from compass_agent.tools.loader import RunTools
from compass_agent.tools.registry import has_catalog_room
from compass_agent.workflows.assets import DYNAMIC_CONTRACT
from compass_agent.workflows.catalog import PREFIX, is_asset_tool, registration

if TYPE_CHECKING:
    from compass_agent.runtime.turn import RuntimeTurn


class RunToolBindings:
    def __init__(
        self,
        executor: RuntimeTurn,
        state,
        route,
        trusted,
        control,
        controlled,
        emit,
        loader,
        discovered,
        supported=True,
        *,
        entries=(),
        workflow=False,
        catalog=None,
    ):
        self.entries = tuple(entries)
        self.assets_by_tool: dict[str, WorkflowAssetView] = {}
        self.workflow = workflow
        self.catalog = catalog
        self.subagent = SubAgent(self)
        self.workflow_tools = (
            WorkflowTools(self, executor.workflow_assets, executor.workflow_drafts)
            if workflow
            else None
        )
        self.executor, self.state, self.route = executor, state, route
        self.trusted, self.control, self.controlled, self.emit = trusted, control, controlled, emit
        self.loader, self.discovered, self.supported = loader, discovered, supported
        self.runtime: RunTools | None = None
        self.budget = controlled.budget if controlled else AutonomyBudget((), AutonomyLimits())
        self.artifacts: list[RunArtifact] = []
        self.todo_plan = controlled.plan if controlled else ExecutionPlan[TodoDefinition]()

    async def with_workflows(self, declarations, snapshot):
        assert self.workflow_tools is not None
        if snapshot is None:
            if len(declarations) >= 16:
                return
            assert self.workflow_tools.assets is not None
            assets = await asyncio.to_thread(
                self.workflow_tools.assets.active_tools, self.trusted, limit=16 - len(declarations)
            )
            candidates = [(asset, None) for asset in assets]
        else:
            candidates = []
            for name, (stored, metadata) in snapshot.items():
                if not is_asset_tool(name):
                    continue
                definition = ToolDefinition.model_validate(stored)
                function = definition.function
                label = metadata["workflowName"]
                asset = WorkflowAssetView(
                    assetId=UUID(hex=name.removeprefix(PREFIX)),
                    name=label,
                    status="active",
                    definitionVersion=1,
                    entryContract=DYNAMIC_CONTRACT,
                    metadataRevision=1,
                    parameters=function.parameters,
                )
                candidates.append((asset, definition))
        for asset, definition in candidates:
            entry = registration(asset, self.workflow_tools.reuse, declaration=definition)
            if entry.definition is None or not has_catalog_room([*declarations, entry.definition]):
                continue
            self.entries += (entry,)
            declarations.append(entry.definition)
            self.assets_by_tool[entry.name] = asset

    def freeze(self):
        if self.runtime is not None:
            return
        context = self.catalog or CatalogContext(
            self.executor.definition.builtin_tools,
            sandbox=self.loader.sandbox is not None,
            workflow=self.workflow,
        )
        entries = [
            *self.entries,
            *registrations(replace(context, workflow=self.workflow), self._handler),
        ]
        # 受管模式下按 Run 固定代次从 PromptReader 叠加已发布的工具描述、参数注释与示例，
        # 确保模型声明、Registry 与 Journal.freeze_catalog 共享同一份精确声明。
        from compass_agent.execution_context import current_execution

        journal = current_execution.get()
        if (
            self.supported
            and journal is not None
            and getattr(journal, "context_runtime", None) is not None
            and getattr(journal, "prompt_reader", None) is not None
        ):
            from sqlalchemy.orm import Session

            from compass_agent.promptops.errors import IncompatibleGeneration

            gen = int(journal.context_runtime["generation"])
            overlaid = []
            with Session(journal.store.engine) as tx:
                for entry in entries:
                    if entry.definition is None or entry.name.startswith(("mcp_", "wf_")):
                        overlaid.append(entry)
                        continue
                    try:
                        wire_def, _ = journal.prompt_reader.tool_text(
                            tx, gen, entry.name, entry.definition
                        )
                        overlaid.append(replace(entry, definition=wire_def))
                    except IncompatibleGeneration:
                        # 仅允许旧代次尚未包含该工具 JSON 时回退代码声明；摘要损坏严格 Fail-Closed
                        overlaid.append(entry)
            entries = overlaid
        self.runtime = self.loader.assemble(
            entries if self.supported else (), self.discovered if self.supported else None
        )

        assert self.runtime is not None
        if journal is not None:
            journal.freeze_catalog(
                self.runtime.registry,
                asset_names={name: asset.name for name, asset in self.assets_by_tool.items()},
            )
        self.emit(
            StreamExtension(
                type="stream.extension",
                payload=RunExtensionPayload(
                    name="compass.tool.catalog",
                    version=1,
                    required=False,
                    data={
                        "catalogId": self.runtime.registry.catalog_id,
                        "loadedMcpTools": len(self.discovered.entries) if self.discovered else 0,
                        "skippedMcpConnections": self.discovered.summary.skipped
                        if self.discovered
                        else 0,
                    },
                ),
            )
        )

    def definitions(self):
        self.freeze()
        assert self.runtime is not None
        return self.runtime.registry.definitions()

    def _handler(self, name):
        if self.workflow_tools:
            if name == SUB_AGENT:
                return self.workflow_tools.subagent
            if name == CREATE_WORKFLOW:
                return self.workflow_tools.create

        async def invoke(args, context):
            if name != "todo_write":
                from compass_agent.tools.contracts import ToolRejected

                raise ToolRejected("unknown_tool")
            parent = next(step for step in self.state.steps if step.id == context.step_id)
            receipt = await execute_todo(self.todo_plan, args, context, parent.index)
            from compass_agent.runtime.session import RuntimeSession

            progress = self.controlled or RuntimeSession((), AutonomyLimits())
            progress.plan = self.todo_plan
            payload = receipt.payload if isinstance(receipt.payload, dict) else {}
            self.emit(
                progress.action_event(
                    str(parent.id),
                    next(
                        i
                        for i, call in enumerate(parent.tool_calls, 1)
                        if call.id == context.call_id
                    ),
                    args["op"],
                    payload.get("code", "ok"),
                    args.get("todoId"),
                )
            )
            return receipt

        return invoke

    async def dispatch(self, step, definitions):
        self.freeze()
        assert self.runtime is not None
        runtime = self.runtime
        trace = self.state.trace
        visible = frozenset(tool.function.name for tool in definitions)
        if self.controlled and step.index >= self.controlled.budget.limits.steps:
            raise AutonomyStopped("max_steps")

        def started(prepared: PreparedToolCall):
            if not trace or not (identifier := trace.calls.get((str(step.id), prepared.call_id))):
                return
            binding = prepared.tool.binding
            fields: dict[str, object] = {
                "detail": trace.tool_detail(
                    identifier, input_json=json_bytes(prepared.args).decode()
                )
            }
            if isinstance(binding, McpBinding):
                fields["origin"] = ExecutionOrigin(
                    kind="mcp", toolName=binding.remote_name, serverId=str(binding.connection_id)
                )
                fields["title"] = binding.remote_name[:160]
            elif isinstance(binding, SandboxBinding):
                fields["executor"] = ExecutionEnvironment(kind="sandbox", runtime="Python")
            if self.workflow_tools and (
                prepared.tool.name in {SUB_AGENT, CREATE_WORKFLOW}
                or prepared.tool.name in self.assets_by_tool
            ):
                self.workflow_tools.start(prepared, identifier, **fields)
            else:
                trace.begin_call(str(step.id), prepared.call_id, **fields)

        def event(value: ToolExecutionEvent):
            record = {
                "runId": str(value.run_id),
                "stepId": str(value.step_id),
                "toolCallId": value.tool_call_id,
                "toolName": value.tool_name,
                "catalogId": runtime.registry.catalog_id,
                "environment": value.environment,
                "effect": value.effect,
                "approval": value.approval,
                "status": value.status,
                "cleanup": value.cleanup,
                "elapsedMs": value.elapsed_ms,
                "reasonCode": value.reason_code,
                "environmentId": value.environment_id,
            }
            logging.getLogger(__name__).info(
                "tool.execution.finished", extra={"tool_execution": record}
            )
            self.emit(
                StreamExtension(
                    type="stream.extension",
                    payload=RunExtensionPayload(
                        name="compass.tool.execution", version=1, required=False, data=record
                    ),
                )
            )
            if trace and (identifier := trace.calls.get((str(step.id), value.tool_call_id))):
                entry = runtime.registry.entries.get(value.tool_name)
                binding = entry.binding if entry else None
                fields = {}
                if isinstance(binding, McpBinding):
                    fields["origin"] = ExecutionOrigin(
                        kind="mcp",
                        toolName=binding.remote_name,
                        serverId=str(binding.connection_id),
                    )
                    fields["title"] = binding.remote_name[:160]
                if value.environment == "sandbox":
                    fields["executor"] = ExecutionEnvironment(
                        kind="sandbox", runtime="Python", environmentId=value.environment_id
                    )
                    fields["title"] = "执行 Python 分析"
                output = value.output_json
                if output is None and value.reason_code:
                    output = json_bytes(
                        {"status": value.status, "code": value.reason_code}
                    ).decode()
                fields["detail"] = trace.tool_detail(identifier, output_json=output)
                status = {
                    "ok": "completed",
                    "empty": "empty",
                    "waiting": "waiting",
                    "unknown": "incomplete",
                    "canceled": "canceled",
                }.get(value.status, "failed")
                trace.finish(
                    identifier,
                    status=status,
                    summary=("执行环境清理未确认" if value.cleanup == "unconfirmed" else None),
                    **fields,
                )

        context = ToolExecutionContext(
            self.trusted,
            self.control.id,
            step.id,
            self.control,
            self.budget,
            visible,
            sources=runtime.sources,
            emit=event,
            on_start=started,
        )
        policy = runtime.policy
        # Tools that declare ordered state changes run serially.
        if any(
            not runtime.registry.entries[name].parallel_safe
            for name in visible
            if name in {call.function.name for call in step.tool_calls}
        ):
            policy = replace(policy, mode="serial")
        results = await self.control.perform(
            lambda: dispatch_batch(runtime.dispatcher, step.tool_calls, context, policy)
        )
        from compass_agent.execution_context import current_execution

        journal = current_execution.get()
        # 解析本步工具名与入参（ExecutionReceipt 仅携带 call_id，需通过 step.tool_calls 关联）
        call_args_by_id: dict[str, dict] = {}
        call_names_by_id: dict[str, str] = {}
        for tool_call in step.tool_calls:
            call_names_by_id[tool_call.id] = tool_call.function.name
            try:
                parsed_args = json.loads(tool_call.function.arguments or "{}")
                if isinstance(parsed_args, dict):
                    call_args_by_id[tool_call.id] = parsed_args
            except Exception:
                pass
        root_obs = getattr(getattr(self.executor, "models", None), "root_observation", None)
        waiting = None
        for result in results:
            payload = (
                result.payload
                if result.payload is not None
                else {"status": result.status, "code": result.reason_code}
            )
            tool_name = call_names_by_id.get(result.call_id, "")
            call_args = call_args_by_id.get(result.call_id, {})
            # 仅对已知多操作内建工具提取白名单操作枚举，避免将外部 MCP/工作流业务参数发往观测链路
            raw_op = call_args.get("op")
            if tool_name == "database_query" and raw_op in {
                "list_connections",
                "list_tables",
                "describe_table",
                "query",
            }:
                tool_op = str(raw_op)
            elif tool_name in {"schedule_read", "schedule_write"} and raw_op in {
                "list",
                "get",
                "create",
                "update",
                "pause",
                "resume",
                "delete",
            }:
                tool_op = str(raw_op)
            else:
                tool_op = "invoke"
            # 发出有界工具执行回执 Span（按 call_id 去重，确保断点恢复重放不重复记账）
            if root_obs is not None:
                observed = getattr(journal, "observed_tool_calls", None)
                if observed is None or result.call_id not in observed:
                    if observed is not None:
                        observed.add(result.call_id)
                    try:
                        with root_obs.child("compass.tool.execute") as tool_span:
                            tool_span.native("type", "tool")
                            tool_span.set(
                                tool_name=tool_name[:64],
                                tool_operation=tool_op,
                                tool_evidence="execution_receipt",
                                tool_call_id=result.call_id[:64],
                                status=result.status[:32],
                            )
                    except Exception:
                        pass
            # 受管模式记录已确认查询观察的 factRefs 与细粒度来源 AccessRef（用于交付核验与读时撤权）
            if (
                journal is not None
                and getattr(journal, "context_runtime", None) is not None
                and result.status in {"ok", "empty"}
            ):
                journal.accepted_fact_refs.add(f"call:{result.call_id}")
                res_id = payload.get("resultId") if isinstance(payload, dict) else None
                if isinstance(res_id, str):
                    journal.accepted_fact_refs.add(res_id)
                entry = runtime.registry.entries.get(tool_name)
                binding = entry.binding if entry else None
                if self.trusted.scope.kind == "tenant":
                    if isinstance(binding, McpBinding):
                        ref_doc = {
                            "tenantId": str(self.trusted.scope.tenant_id),
                            "workspaceId": str(self.trusted.scope.workspace_id),
                            "binding": str(binding.connection_id),
                            "revision": str(binding.revision),
                            "kind": "mcp",
                        }
                        if ref_doc not in journal.accepted_source_refs:
                            journal.accepted_source_refs.append(ref_doc)
                    elif tool_name == "database_query" and tool_op == "query":
                        # 优先采用只读快照采集的 Retail 行/列凭据，缺省降级为 ephemeral
                        src_entry = runtime.sources.get(res_id) if isinstance(res_id, str) else None
                        ref_doc = src_entry.access_ref if src_entry is not None else None
                        if not isinstance(ref_doc, dict):
                            conn_id = call_args.get("connection_id") or str(
                                self.trusted.scope.workspace_id
                            )
                            ref_doc = {
                                "tenantId": str(self.trusted.scope.tenant_id),
                                "workspaceId": str(self.trusted.scope.workspace_id),
                                "binding": str(conn_id),
                                "revision": "1",
                                "kind": "ephemeral",
                            }
                        if ref_doc not in journal.accepted_source_refs:
                            journal.accepted_source_refs.append(ref_doc)
            self.artifacts.extend(
                RunArtifact(
                    id=ref.id,
                    name="chart.png",
                    mediaType="image/png",
                    byteSize=ref.byte_size,
                    stepId=str(ref.step_id),
                    toolCallId=ref.tool_call_id,
                )
                for ref in result.artifacts
            )
            if result.artifacts or result.artifact_status != "none":
                payload = {
                    "result": payload,
                    "artifactStatus": result.artifact_status,
                    "artifacts": [
                        {
                            "id": ref.id,
                            "name": ref.name,
                            "mediaType": ref.media_type,
                            "byteSize": ref.byte_size,
                        }
                        for ref in result.artifacts
                    ],
                }
            observation = json_bytes(payload).decode()
            self.state.record_tool_result(
                step,
                ToolResult(
                    result.call_id,
                    "ok" if result.status in {"ok", "empty"} else "error",
                    observation,
                ),
            )
            if result.cleanup == "unconfirmed":
                raise ResourceUnconfirmed()
            if result.status in {"canceled", "timeout"}:
                if result.status == "timeout":
                    raise AutonomyStopped("execution_timeout")
                raise PhaseCanceled(cleanup_confirmed=True)
            if result.proposal is not None:
                waiting = RunWaiting(
                    status="waiting",
                    runId=str(self.control.id),
                    waitId=str(uuid5(self.control.id, str(step.id) + result.call_id)),
                    nodeKey="tool_approval",
                    continuation="execute_tool",
                    proposal=result.proposal,
                )
        return waiting
