"""Bind trusted business handlers to the same per-Run catalog as remote tools."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from typing import TYPE_CHECKING
from uuid import uuid5

from compass_agent.execution_context import uuid4
from compass_agent.harness.autonomy import AutonomyBudget, AutonomyLimits, AutonomyStopped
from compass_agent.harness.context import generate_input
from compass_agent.harness.contracts import AgentState, Step, ToolResult
from compass_agent.harness.controlled_run import ActionOutcome
from compass_agent.harness.plan import CompleteTodo
from compass_agent.schemas import (
    BudgetProposal,
    ExecutionDisplay,
    ExecutionEnvironment,
    ExecutionOrigin,
    RunArtifact,
    RunCompleted,
    RunExtensionPayload,
    RunWaiting,
    StreamExtension,
    ToolCall,
    ToolCallFunction,
)
from compass_agent.tools.batch import dispatch_batch
from compass_agent.tools.builtin.budget_proposal import budget_proposal_tool
from compass_agent.tools.builtin.python_analysis import python_analysis_tool
from compass_agent.tools.builtin.retail.handler import retail_source
from compass_agent.tools.contracts import (
    AuthorizedInput,
    ExecutionReceipt,
    InProcessBinding,
    McpBinding,
    PhaseCanceled,
    RegisteredTool,
    ResourceUnconfirmed,
    ToolExecutionContext,
    ToolPolicy,
    json_bytes,
)
from compass_agent.tools.loader import RunTools
from compass_agent.tools.registry import bounded_payload, parse_arguments

if TYPE_CHECKING:
    from compass_agent.harness.executor import AgentExecutor


class HarnessTools:
    def __init__(
        self,
        executor: AgentExecutor,
        state,
        route,
        trusted,
        control,
        controlled,
        emit,
        loader,
        discovered,
        supported=True,
        source_validator=None,
    ):
        self.source_validator = source_validator
        self.executor, self.state, self.route = executor, state, route
        self.trusted, self.control, self.controlled, self.emit = trusted, control, controlled, emit
        self.loader, self.discovered, self.supported = loader, discovered, supported
        self.runtime: RunTools | None = None
        self.budget = (
            controlled.budget if controlled else AutonomyBudget((), AutonomyLimits(tools=80))
        )
        self.call_states: dict[str, AgentState] = {}
        self.completed: dict[str, RunCompleted | RunWaiting] = {}
        self.has_external_observation = False
        self.artifacts: list[RunArtifact] = []
        self.business_indices: dict[tuple[str, str], int] = {}

    def freeze(self):
        if self.runtime is not None:
            return
        definitions = generate_input(
            self.executor.definition,
            self.state.messages,
            None,
            self.route,
            controlled=self.controlled is not None,
            extra_tools=self.state.hybrid.tool_definitions() if self.state.hybrid else (),
        ).tools
        entries = [budget_proposal_tool()]
        for definition in definitions:
            name = definition.function.name
            orchestration = bool(self.state.hybrid and self.state.hybrid.owns_tool(name))
            entries.append(
                RegisteredTool(
                    name,
                    definition,
                    ToolPolicy(),
                    InProcessBinding(self._handler(name), orchestrates=orchestration),
                    parse_arguments,
                    lambda args, context: context.require_running(),
                    bounded_payload,
                    # Todo, verification and workflow handlers advance shared business state.
                    parallel_safe=name in {"retail_sales", "database_query"},
                )
            )
        if self.supported and self.loader.sandbox is not None and self.route.retail_binding:
            entries.append(python_analysis_tool())
        self.runtime = self.loader.assemble(
            entries if self.supported else (), self.discovered if self.supported else None
        )

        assert self.runtime is not None
        from compass_agent.execution_context import current_execution

        if journal := current_execution.get():
            journal.freeze_catalog(self.runtime.registry)
        self.emit(
            StreamExtension(
                type="stream.extension",
                payload=RunExtensionPayload(
                    name="compass.tool.catalog",
                    version=1,
                    required=False,
                    data={
                        "catalogId": self.runtime.registry.catalog_id,
                        "loadedMcpTools": self.discovered.summary.loaded if self.discovered else 0,
                        "skippedMcpConnections": self.discovered.summary.skipped
                        if self.discovered
                        else 0,
                    },
                ),
            )
        )

    async def admit_budget(self, proposal):
        self.freeze()
        assert self.runtime is not None
        context = ToolExecutionContext(
            self.trusted,
            self.control.id,
            uuid4(),
            self.control,
            self.budget,
            frozenset(),
            caller="workflow",
        )
        call = ToolCall(
            id="budget_decision",
            type="function",
            function=ToolCallFunction(
                name="apply_budget", arguments=proposal.model_dump_json(by_alias=True)
            ),
        )
        (result,) = await dispatch_batch(
            self.runtime.dispatcher, (call,), context, replace(self.runtime.policy, mode="serial")
        )
        assert isinstance(result.proposal, BudgetProposal)
        return result.proposal

    def definitions(self):
        self.freeze()
        assert self.runtime is not None
        return self.runtime.registry.definitions()

    def _handler(self, name):
        async def invoke(args, context):
            parent = next(step for step in self.state.steps if step.id == context.step_id)
            original = next(call for call in parent.tool_calls if call.id == context.call_id)
            call = original.model_copy(
                update={
                    "function": original.function.model_copy(
                        update={"arguments": json_bytes(args).decode()}
                    )
                }
            )
            step = Step(parent.id, parent.index, parent.model_call_id, tool_calls=(call,))
            local = AgentState([])
            local.export_candidate = self.state.export_candidate
            local.retail_results = self.state.retail_results
            local.database_results = self.state.database_results
            local.latest_database_result = self.state.latest_database_result
            local.hybrid, local.trace = self.state.hybrid, self.state.trace
            local.workflow_submissions = self.state.workflow_submissions
            local.workflow_script_failure = self.state.workflow_script_failure
            offset = next(i for i, c in enumerate(parent.tool_calls) if c.id == context.call_id)

            def emit_business(event):
                if event.type in {"tool.started", "tool.finished"}:
                    key = (event.payload.step_id, event.payload.tool_call_id)
                    if event.type == "tool.started":
                        self.business_indices[key] = 1 + sum(
                            step_id == key[0] for step_id, _ in self.business_indices
                        )
                    event = event.model_copy(
                        update={
                            "payload": event.payload.model_copy(
                                update={"tool_index": self.business_indices[key]}
                            )
                        }
                    )
                self.emit(event)

            if self.controlled:
                completed = await self.executor._controlled_actions(
                    local,
                    step,
                    self.route,
                    context.control,
                    self.controlled,
                    emit_business,
                    admitted=True,
                    tool_index_offset=offset,
                )
            else:
                completed = await self.executor._classic_actions(
                    local,
                    step,
                    self.route,
                    context.control,
                    emit_business,
                    tool_index_offset=offset,
                )
            self.call_states[context.call_id] = local
            self.state.export_candidate = local.export_candidate
            self.state.latest_database_result = local.latest_database_result
            self.state.workflow_script_failure = local.workflow_script_failure
            if completed is not None:
                self.completed[context.call_id] = completed
            self._capture_sources(context)
            result = step.tool_results[0]
            return ExecutionReceipt(
                context.call_id,
                result.status,
                "confirmed",
                json.loads(result.observation_json),
            )

        return invoke

    def _capture_sources(self, context):
        assert self.runtime is not None
        for identifier, result in self.state.database_results.items():
            self.runtime.sources[identifier] = AuthorizedInput(
                context.run_id,
                context.owner,
                json.loads(result.observation()),
                self.source_validator,
            )
        for identifier, result in self.state.retail_results.items():
            self.runtime.sources[identifier] = AuthorizedInput(
                context.run_id, context.owner, retail_source(result), self.source_validator
            )
        if self.controlled:
            for identifier, proof in self.controlled.verifier.by_id.items():
                self.runtime.sources[identifier] = AuthorizedInput(
                    context.run_id,
                    context.owner,
                    retail_source(proof.result),
                    self.source_validator,
                )

    def _valid_batch(self, step):
        calls = step.tool_calls
        submissions = {
            "submit_analysis",
            "submit_database_result",
        } | self.state.workflow_submissions
        if self.controlled and step.index == self.controlled.budget.limits.steps:
            if calls[-1].function.name not in submissions:
                raise AutonomyStopped("max_steps")
            for call in calls[:-1]:
                try:
                    valid = call.function.name == "todo_write" and isinstance(
                        self.controlled.parse(call), CompleteTodo
                    )
                except (ValueError, RecursionError):
                    valid = False
                if not valid:
                    raise AutonomyStopped("max_steps")
        return not (
            any(call.function.name in submissions for call in calls[:-1])
            or len(calls) > 1
            and self.state.hybrid
            and any(self.state.hybrid.owns_tool(call.function.name) for call in calls)
        )

    async def dispatch(self, step, definitions):
        self.freeze()
        assert self.runtime is not None
        runtime = self.runtime
        trace = self.state.trace
        visible = frozenset(tool.function.name for tool in definitions)
        if not self._valid_batch(step):
            for call in step.tool_calls:
                self.state.record_tool_result(
                    step, ToolResult(call.id, "error", '{"status":"error","code":"invalid_batch"}')
                )
                if trace and (identifier := trace.calls.get((str(step.id), call.id))):
                    trace.finish(identifier, "failed", summary="本组调用不符合执行约束")
            if self.controlled:
                self.controlled.stop.record(ok=False, progress=False)
            return None

        def event(value):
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
                    fields["title"] = "调用 MCP 工具"
                if value.environment == "sandbox":
                    fields["executor"] = ExecutionEnvironment(
                        kind="sandbox", runtime="Python", environmentId=value.environment_id
                    )
                    fields["title"] = "执行 Python 分析"
                if value.output_preview is not None and not isinstance(binding, InProcessBinding):
                    fields["display"] = ExecutionDisplay(
                        policy="preview", outputPreview=value.output_preview, language="json"
                    )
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
                    summary=(
                        "等待审批"
                        if value.status == "waiting"
                        else "执行环境清理未确认"
                        if value.cleanup == "unconfirmed"
                        else value.reason_code or "执行完成"
                    ),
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
            on_start=lambda call_id: trace.begin_call(str(step.id), call_id) if trace else None,
        )
        policy = runtime.policy
        # Stateful business handlers retain their ordered workflow semantics.
        if (
            self.controlled and (self.controlled.plan.version or self.controlled.require_plan)
        ) or any(
            not runtime.registry.entries[name].parallel_safe
            for name in visible
            if name in {call.function.name for call in step.tool_calls}
        ):
            policy = replace(policy, mode="serial")
        results = await self.control.perform(
            lambda: dispatch_batch(runtime.dispatcher, step.tool_calls, context, policy)
        )
        waiting = None
        for result in results:
            if local := self.call_states.pop(result.call_id, None):
                self.state.export_candidate = local.export_candidate
                self.state.latest_database_result = local.latest_database_result
            if self.controlled and result.cleanup == "not_started" and result.status == "rejected":
                reason = (
                    "blocked_by_prior_action"
                    if result.reason_code == "batch_stopped"
                    else result.reason_code or "unknown_tool"
                )
                action = ActionOutcome("unknown", reason)
                self.emit(
                    self.controlled.action_event(
                        str(step.id),
                        next(i for i, c in enumerate(step.tool_calls, 1) if c.id == result.call_id),
                        action,
                    )
                )
                if reason != "blocked_by_prior_action":
                    self.controlled.stop.record(ok=False, progress=False)
                result = replace(result, payload={"status": "error", "code": reason})
            payload = (
                result.payload
                if result.payload is not None
                else {"status": result.status, "code": result.reason_code}
            )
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
            entry = runtime.registry.entries.get(
                next(call.function.name for call in step.tool_calls if call.id == result.call_id)
            )
            if entry and not isinstance(entry.binding, InProcessBinding) and result.status == "ok":
                self.has_external_observation = True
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
        if waiting is not None:
            return waiting
        return next(
            (self.completed[call.id] for call in step.tool_calls if call.id in self.completed), None
        )
