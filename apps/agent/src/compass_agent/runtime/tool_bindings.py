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

    def _build_semantic_runtime(self, journal):
        """按当前 Run 持久存储与数据连接构造企业语义工具调度器。"""
        from compass_agent.data_connections.connections import DataConnections
        from compass_agent.semantic.client import WebSemanticClient
        from compass_agent.semantic.execution import SemanticMetricExecutor
        from compass_agent.semantic.offers import SemanticOfferStore
        from compass_agent.semantic.tool import SemanticToolRuntime
        from compass_agent.settings import get_settings

        settings = get_settings()
        web_client = getattr(
            journal.store, "semantic_client", None
        ) or WebSemanticClient.from_settings(settings)
        state_key = settings.compass_runtime_state_key.get_secret_value()
        offer_store = SemanticOfferStore(journal.store.engine, state_key)
        checker = getattr(journal.store, "source_access", None)
        dc = getattr(checker, "_data_connections", None) or DataConnections(
            journal.store.engine, settings
        )
        executor = SemanticMetricExecutor(web_client, dc)
        return SemanticToolRuntime(
            web_client=web_client,
            offer_store=offer_store,
            executor=executor,
        )

    def _handler(self, name):
        if self.workflow_tools:
            if name == SUB_AGENT:
                return self.workflow_tools.subagent
            if name == CREATE_WORKFLOW:
                return self.workflow_tools.create

        semantic_tools = {
            "search_semantics",
            "get_metric_definition",
            "resolve_semantics",
            "query_metric",
            "discover_semantic_candidates",
            "review_semantic_change",
            "submit_semantic_change",
        }
        if name in semantic_tools:

            async def invoke_semantic(args, context):
                import hashlib
                from datetime import UTC, datetime

                from compass_agent.execution_context import current_execution, execution_path
                from compass_agent.models.errors import ModelError
                from compass_agent.schemas import ToolApprovalProposal
                from compass_agent.tools.contracts import ExecutionReceipt, ToolRejected

                journal = current_execution.get()
                if journal is None or self.trusted.scope.kind != "tenant":
                    raise ToolRejected("semantic_unavailable")

                original_args = dict(args)

                async def _execute_semantic() -> dict:
                    exec_args = dict(original_args)
                    # 检查本工具调用是否已在上一轮等待中由用户确认完毕
                    matched_decision = None
                    for approved in reversed(getattr(journal, "approved_proposals", ())):
                        if (
                            approved.get("kind") == "semantic"
                            and approved.get("toolName") == name
                            and approved.get("toolCallId") == context.call_id
                            and isinstance(approved.get("semanticDecision"), dict)
                        ):
                            matched_decision = approved["semanticDecision"]
                            break

                    if matched_decision is not None:
                        skind = matched_decision.get("semanticKind")
                        if skind in {"semantic_draft", "semantic_revision"}:
                            return {
                                "status": "ok",
                                "payload": {
                                    "status": "saved",
                                    "draft": matched_decision.get("draft"),
                                    "message": "用户已确认并成功保存语义草稿。",
                                },
                                "accessRefs": [],
                                "factRefs": [],
                                "waitRequest": None,
                            }
                        if skind == "semantic_result_choice" and matched_decision.get(
                            "selectedOfferId"
                        ):
                            exec_args = {
                                **exec_args,
                                "result_ref": matched_decision["selectedOfferId"],
                            }

                    sem_rt = self._build_semantic_runtime(journal)
                    registry_meta = getattr(journal, "semantic_registry", None) or {}
                    pinned_releases = list(registry_meta.get("releaseIds") or []) or None
                    run_facts = getattr(journal, "run_facts", None) or {}
                    cutoff = datetime.now(UTC)
                    if isinstance(run_facts.get("acceptedAt"), str):
                        try:
                            cutoff = datetime.fromisoformat(run_facts["acceptedAt"])
                        except ValueError:
                            pass

                    try:
                        if name == "search_semantics":
                            out = await sem_rt.search_semantics(
                                principal=self.trusted,
                                session_id=journal.session_id,
                                run_id=self.control.id,
                                call_id=context.call_id,
                                args=exec_args,
                                pinned_release_ids=pinned_releases,
                            )
                        elif name == "get_metric_definition":
                            out = await sem_rt.get_metric_definition(
                                principal=self.trusted,
                                args=exec_args,
                                pinned_release_ids=pinned_releases,
                            )
                        elif name == "resolve_semantics":
                            out = await sem_rt.resolve_semantics(
                                principal=self.trusted,
                                session_id=journal.session_id,
                                run_id=self.control.id,
                                args=exec_args,
                                pinned_release_ids=pinned_releases,
                            )
                        elif name == "query_metric":
                            out = await sem_rt.query_metric(
                                principal=self.trusted,
                                session_id=journal.session_id,
                                run_id=self.control.id,
                                args=exec_args,
                                effective_cutoff=cutoff,
                                pinned_release_ids=pinned_releases,
                            )
                        elif name == "discover_semantic_candidates":
                            out = await sem_rt.discover_semantic_candidates(
                                principal=self.trusted,
                                session_id=journal.session_id,
                                run_id=self.control.id,
                                args=exec_args,
                            )
                        elif name == "review_semantic_change":
                            out = await sem_rt.review_semantic_change(
                                principal=self.trusted,
                                args=exec_args,
                            )
                        else:
                            out = await sem_rt.submit_semantic_change(
                                principal=self.trusted,
                                args=exec_args,
                            )
                    except ModelError as error:
                        # 业务/鉴权领域错误转为已确认未启动拒绝，避免触发 cleanup_unconfirmed
                        raise ToolRejected(error.code) from None

                    return {
                        "status": "waiting" if out.wait_request is not None else "ok",
                        "payload": out.payload,
                        "accessRefs": [r.to_dict() for r in out.access_refs],
                        "factRefs": list(out.fact_refs),
                        "waitRequest": out.wait_request,
                    }

                # 通过 ExecutionJournal 确定性记录已收敛语义工具结果，
                # 防止 BoundaryYield 重放改写 queryRef 破坏 continuation 摘要
                if hasattr(journal, "local_read_settled"):
                    record = await journal.local_read_settled(
                        f"{execution_path.get()}/semantic:{name}:{context.call_id}",
                        {"tool": name, "args": original_args},
                        _execute_semantic,
                        should_accept=lambda rec: rec.get("waitRequest") is None,
                    )
                else:
                    record = await _execute_semantic()

                # 无论首次执行还是检查点重放，统一将语义来源凭据、正式 factId 与回执合入 Run 血缘
                for ref_dict in record.get("accessRefs") or ():
                    if isinstance(ref_dict, dict) and ref_dict not in journal.accepted_source_refs:
                        journal.accepted_source_refs.append(ref_dict)
                for fid in record.get("factRefs") or ():
                    if isinstance(fid, str):
                        journal.accepted_fact_refs.add(fid)

                payload = record.get("payload") or {}
                if (
                    name == "query_metric"
                    and record.get("status") == "ok"
                    and isinstance(payload, dict)
                ):
                    res_id = payload.get("resultId")
                    if not any(
                        isinstance(existing, dict) and existing.get("resultId") == res_id
                        for existing in journal.formal_receipts
                    ):
                        journal.formal_receipts.append(payload)

                wait_request = record.get("waitRequest")
                if wait_request is not None:
                    skind = str(wait_request.get("semanticKind") or "choice")
                    prompt_summary = str(
                        wait_request.get("prompt")
                        or (
                            "请确认要保存的指标草稿定义。"
                            if skind == "semantic_draft"
                            else "请确认要修订的指标字段差异。"
                            if skind == "semantic_revision"
                            else "请选择本次查询适用的业务口径。"
                        )
                    )[:2000]
                    args_digest = hashlib.sha256(json_bytes(original_args)).hexdigest()
                    proposal = ToolApprovalProposal(
                        proposalId=str(
                            uuid5(
                                self.control.id,
                                f"semantic:{context.step_id}:{context.call_id}:{skind}",
                            )
                        ),
                        toolName=name,
                        toolCallId=context.call_id,
                        argumentsDigest=args_digest,
                        summary=prompt_summary,
                    )
                    journal.pending_proposal = {
                        "kind": "semantic",
                        "semanticKind": skind,
                        "semanticPayload": wait_request,
                        "toolName": name,
                        "toolCallId": context.call_id,
                        "proposal": proposal.model_dump(mode="json", by_alias=True),
                    }
                    return ExecutionReceipt(
                        context.call_id,
                        "waiting",
                        "confirmed",
                        payload,
                    )

                return ExecutionReceipt(context.call_id, "ok", "confirmed", payload)

            return invoke_semantic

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
            args = prepared.args
            if prepared.tool.name in {"search_documents", "read_document"}:
                args = {}
            fields: dict[str, object] = {
                "detail": trace.tool_detail(identifier, input_json=json_bytes(args).decode())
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
                # Do not expose snippets or private lookup handles through execution details.
                if value.tool_name in {"search_documents", "read_document"}:
                    output = json_bytes({"status": value.status}).decode()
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
                        # 为已开启语义治理的会话留存加密开放查询回执（open_result）
                        # 以支持跨轮“保存为指标”
                        if (
                            getattr(journal, "semantic_registry", None) is not None
                            and isinstance(res_id, str)
                            and isinstance(payload, dict)
                        ):
                            try:
                                from compass_agent.semantic.offers import SemanticOfferStore
                                from compass_agent.settings import get_settings

                                key = get_settings().compass_runtime_state_key.get_secret_value()
                                if key:
                                    offer_store = SemanticOfferStore(journal.store.engine, key)
                                    sql_preview = str(call_args.get("sql") or "")[:400]
                                    offer_store.create(
                                        session_id=journal.session_id,
                                        run_id=self.control.id,
                                        owner_id=self.trusted.actor_user_id,
                                        kind="open_result",
                                        offer_id=UUID(res_id),
                                        payload={
                                            "calculationMode": "open_sql",
                                            "resultId": res_id,
                                            "title": "开放明细查询结果",
                                            "summary": sql_preview,
                                            "columns": payload.get("columns", []),
                                            "rowCount": len(payload.get("rows") or []),
                                            "accessRef": ref_doc,
                                        },
                                    )
                            except Exception:
                                pass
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
            proposal = result.proposal
            if (
                proposal is None
                and result.status == "waiting"
                and journal is not None
                and isinstance(journal.pending_proposal, dict)
                and journal.pending_proposal.get("toolCallId") == result.call_id
                and isinstance(journal.pending_proposal.get("proposal"), dict)
            ):
                from compass_agent.schemas import ToolApprovalProposal

                proposal = ToolApprovalProposal.model_validate(journal.pending_proposal["proposal"])
            if proposal is not None:
                # 语义两段式确认（semantic_result_choice -> semantic_draft）复用同一步与 call_id
                # 按 semanticKind 区分 waitId，避免 agent_wait 主键冲突
                semantic_suffix = (
                    f":{journal.pending_proposal.get('semanticKind')}"
                    if (
                        journal is not None
                        and isinstance(journal.pending_proposal, dict)
                        and journal.pending_proposal.get("toolCallId") == result.call_id
                        and journal.pending_proposal.get("semanticKind")
                    )
                    else ""
                )
                waiting = RunWaiting(
                    status="waiting",
                    runId=str(self.control.id),
                    waitId=str(
                        uuid5(self.control.id, f"{step.id}{result.call_id}{semantic_suffix}")
                    ),
                    nodeKey="tool_approval",
                    continuation="execute_tool",
                    proposal=proposal,
                )
        return waiting
