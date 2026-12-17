"""Finite ReAct runner for one authorized analysis Run."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Literal
from uuid import UUID, uuid5

from compass_agent.harness.autonomy import AutonomyBudget, AutonomyStopped
from compass_agent.harness.context import (
    AgentDefinition,
    RunRoute,
    generate_input,
)
from compass_agent.harness.contracts import AgentState, RunFailure, Step, ToolResult
from compass_agent.harness.controlled_run import (
    ActionOutcome,
    ControlledRun,
    parse_failure,
)
from compass_agent.harness.plan import CompleteTodo, TodoRejected
from compass_agent.harness.verifier import (
    render_answer,
)
from compass_agent.llm.contracts import RuntimeDelta
from compass_agent.llm.policy import LogicalPolicy
from compass_agent.models.errors import ModelError
from compass_agent.models.service import ModelInvocationCanceled, ModelService
from compass_agent.schemas import (
    RUN_STREAM_LIMITS,
    AnalysisFileNone,
    ChatMessage,
    GenerateInput,
    RunCompleted,
    RunError,
    RunExtensionPayload,
    RunProgressEvent,
    RunResult,
    RunToolPreparation,
    RunWaiting,
    StepFinished,
    StepFinishedPayload,
    StepStarted,
    StepStartedPayload,
    StreamExtension,
    TextDeltaEvent,
    ToolCall,
    ToolDeltaEvent,
    ToolEmptyPayload,
    ToolFailedPayload,
    ToolFinished,
    ToolStarted,
    ToolStartedPayload,
    ToolSucceededPayload,
    TrustedContext,
)
from compass_agent.tools.builtin.database import (
    DATABASE_QUERY,
    SUBMIT_DATABASE_RESULT,
    SubmitDatabaseResult,
    database_input_preview,
    query_database,
)
from compass_agent.tools.builtin.export import (
    ExportCandidate,
    build_analysis_file,
    select_export_candidate,
)
from compass_agent.tools.builtin.retail.handler import (
    PreparedRetailCall,
    RetailQueryResult,
    failed_retail_result,
    parse_tool_arguments,
    prepare_retail_call,
    retail_observation,
)
from compass_agent.tools.contracts import ExecutionError as WorkflowError
from compass_agent.tools.contracts import (
    PhaseCanceled,
    ResourceUnconfirmed,
    ToolControl,
    json_bytes,
)

StepStatus = Literal["running", "completed", "failed", "canceled"]
EmitProgress = Callable[[RunProgressEvent], None]
RetailQuery = Callable[[PreparedRetailCall, ToolControl], Awaitable[RetailQueryResult]]
DATABASE_TOOLS = {DATABASE_QUERY, SUBMIT_DATABASE_RESULT}
SUBMISSIONS = {"submit_analysis", SUBMIT_DATABASE_RESULT}
SCRIPT_REPAIR_INSTRUCTION = (
    "重新调用 run_dynamic_workflow，修正 JS 函数体后再执行。"
    "直接使用 args、agent、parallel，执行成功后引用新的 executionId。"
)


class AgentExecutor:
    models: ModelService
    definition: AgentDefinition
    retail_query: RetailQuery

    async def execute(
        self,
        state: AgentState,
        route: RunRoute,
        context: TrustedContext,
        control: ToolControl,
        controlled: ControlledRun | None,
        emit: EmitProgress,
        *,
        workflow_tools: frozenset[str] | None = None,
        max_steps: int = RUN_STREAM_LIMITS["steps"],
    ) -> RunResult:
        from compass_agent.execution_context import current_execution, execution_path

        if controlled and (journal := current_execution.get()):
            journal.state_providers[execution_path.get()] = controlled.checkpoint_state
        budget = controlled.budget if controlled else None
        workflow_retry_used = False
        for index in range(1, max_steps + 1):
            control.require_running()
            if budget:
                budget.require_step()
            step = state.start_step(index)
            if budget:
                budget.generation = step.model_call_id
            emit(
                StepStarted(
                    type="step.started",
                    payload=StepStartedPayload(
                        stepId=str(step.id),
                        stepIndex=step.index,
                        modelCallId=str(step.model_call_id),
                    ),
                )
            )
            request = generate_input(
                self.definition,
                state.messages,
                state.continuation_token,
                route,
                controlled=controlled is not None,
                extra_tools=state.hybrid.tool_definitions() if state.hybrid else (),
            )
            if state.tools is not None:
                request = request.model_copy(update={"tools": state.tools.definitions()})
            allowed_workflows = workflow_tools
            if workflow_tools is not None:
                if state.hybrid and "reuse_workflow" in workflow_tools:
                    allowed_workflows = workflow_tools | state.hybrid.registered.keys()
                assert allowed_workflows is not None
                request = request.model_copy(
                    update={
                        "tools": [
                            tool
                            for tool in request.tools
                            if tool.function.name in allowed_workflows
                        ]
                    }
                )
            result = await control.perform(
                lambda step=step, request=request: self._invoke_model(
                    step, request, route, context, control, budget, emit
                ),
                timeout_s=25 if budget is not None else None,
            )
            if budget:
                if result.error_code == "resource_cleanup_failed":
                    raise ResourceUnconfirmed("model cleanup unconfirmed")
                budget.require_continue()
                if result.error_code == "model_timeout":
                    raise AutonomyStopped("execution_timeout")
            self._require_complete(result)
            calls = tuple(result.tool_calls)
            if state.trace:
                state.trace.bind_calls(
                    str(step.id), calls, state.hybrid.registered if state.hybrid else ()
                )
            if allowed_workflows is not None and (
                not calls or any(call.function.name not in allowed_workflows for call in calls)
            ):
                if state.workflow_script_failure and not workflow_retry_used:
                    # Resend the prior tool observation with its original continuation.
                    workflow_retry_used = True
                    self._finish_step(step, "completed", emit)
                    continue
                raise WorkflowError(state.workflow_script_failure or "workflow_submission_required")
            if not calls:
                database_result = (
                    None if controlled and controlled.plan.version else state.latest_database_result
                )
                if (
                    state.tools
                    and state.tools.has_external_observation
                    and not (controlled and controlled.plan.version)
                ):
                    answer = self._final_answer(result.text)
                elif database_result is not None:
                    answer = database_result.answer()
                elif (
                    state.tools
                    and state.tools.has_external_observation
                    and not (controlled and (controlled.plan.version or controlled.verifier.by_id))
                ):
                    answer = self._final_answer(result.text)
                elif controlled:
                    answer = controlled.ordinary_answer(
                        result.text, scene_id=route.scene_id, tools_enabled=route.tools_enabled
                    )
                else:
                    answer = self._final_answer(result.text)
                control.require_running()
                candidate = RunCompleted(
                    status="completed",
                    finalAnswer=answer,
                    file=AnalysisFileNone(status="none")
                    if database_result
                    else build_analysis_file(state.export_candidate, control.id),
                )
                self._finish_step(step, "completed", emit)
                return candidate
            if len(calls) > RUN_STREAM_LIMITS["toolsPerStep"]:
                raise RunFailure("model_incomplete")
            if (
                not controlled
                and index == max_steps
                and not (len(calls) == 1 and calls[0].function.name == SUBMIT_DATABASE_RESULT)
            ):
                raise RunFailure("step_limit")
            if not result.continuation_token:
                raise RunFailure("model_incomplete")
            step.tool_calls = calls
            state.messages.append(
                ChatMessage(
                    role="assistant",
                    content=result.text,
                    tool_calls=list(calls),
                )
            )
            state.continuation_token = result.continuation_token
            if state.tools is not None:
                completed = await state.tools.dispatch(step, request.tools)
            elif controlled:
                completed = await self._controlled_actions(
                    state, step, route, control, controlled, emit
                )
            else:
                completed = await self._classic_actions(state, step, route, control, emit)
            self._finish_step(step, "completed", emit)
            if completed is not None:
                control.require_running()
                candidate = completed
                return candidate
        raise RunFailure("step_limit")

    async def _classic_actions(
        self,
        state: AgentState,
        step: Step,
        route: RunRoute,
        control: ToolControl,
        emit: EmitProgress,
        *,
        tool_index_offset: int = 0,
    ) -> RunCompleted | None:
        tool_index = tool_index_offset
        for index_in_batch, call in enumerate(step.tool_calls, start=1):
            control.require_running()
            if call.function.name in DATABASE_TOOLS:
                if call.function.name == DATABASE_QUERY and route.database_enabled:
                    tool_index += 1
                outcome, completed = await self._database_action(
                    state,
                    step,
                    call,
                    tool_index,
                    route,
                    control,
                    emit,
                    last=index_in_batch == len(step.tool_calls),
                )
                state.record_tool_result(
                    step,
                    ToolResult(
                        call.id,
                        "ok" if outcome.ok else "error",
                        outcome.observation or f'{{"status":"error","code":"{outcome.code}"}}',
                    ),
                )
                if completed is not None:
                    return completed
                continue
            tool_index += 1
            prepared = prepare_retail_call(
                call, None if route.database_only else route.retail_binding
            )
            emit(
                ToolStarted(
                    type="tool.started",
                    payload=ToolStartedPayload(
                        stepId=str(step.id),
                        toolCallId=call.id,
                        toolIndex=tool_index,
                        toolKind=prepared.tool_kind,
                        params=prepared.params,
                        inputPreview=prepared.params.model_dump_json(by_alias=True)
                        if prepared.params
                        else None,
                    ),
                )
            )
            outcome = (
                failed_retail_result(prepared)
                if prepared.safe_error is not None
                else await control.perform(
                    lambda prepared=prepared: self.retail_query(prepared, control)
                )
            )
            control.require_running()
            query_id = str(uuid5(control.id, str(step.id) + call.id))
            if outcome.status == "ok":
                state.retail_results[query_id] = outcome
            tool_result = ToolResult(
                tool_call_id=call.id,
                status=outcome.status,
                observation_json=retail_observation(outcome, query_id=query_id),
            )
            state.record_tool_result(step, tool_result)
            state.export_candidate = select_export_candidate(
                state.export_candidate,
                step.id,
                call.id,
                outcome,
            )
            emit(
                ToolFinished(
                    type="tool.finished",
                    payload=self._tool_finished(
                        step,
                        tool_index,
                        call.id,
                        outcome,
                    ),
                )
            )
        return None

    async def _controlled_actions(
        self,
        state: AgentState,
        step: Step,
        route: RunRoute,
        control: ToolControl,
        run: ControlledRun,
        emit: EmitProgress,
        *,
        admitted: bool = False,
        tool_index_offset: int = 0,
    ) -> RunCompleted | RunWaiting | None:
        calls = step.tool_calls
        final_step = step.index == run.budget.limits.steps
        if final_step and not admitted:
            if calls[-1].function.name not in (SUBMISSIONS | state.workflow_submissions):
                raise AutonomyStopped("max_steps")
            for call in calls[:-1]:
                try:
                    complete = call.function.name == "todo_write" and isinstance(
                        run.parse(call), CompleteTodo
                    )
                except (ValueError, RecursionError):
                    complete = False
                if not complete:
                    raise AutonomyStopped("max_steps")
        invalid_batch = any(
            call.function.name in (SUBMISSIONS | state.workflow_submissions) for call in calls[:-1]
        ) or (
            len(calls) > 1
            and state.hybrid is not None
            and any(state.hybrid.owns_tool(call.function.name) for call in calls)
        )
        if invalid_batch and not admitted:
            outcome = ActionOutcome("submit", "invalid_batch")
            for index, call in enumerate(calls, 1):
                if state.trace:
                    identifier = state.trace.calls.get((str(step.id), call.id))
                    if identifier:
                        state.trace.finish(identifier, "failed", summary="本组调用不符合执行约束")
                state.record_tool_result(
                    step, ToolResult(call.id, "error", run.observation(outcome))
                )
                emit(run.action_event(str(step.id), index, outcome))
            run.stop.record(ok=False, progress=False)
            return None

        blocked = False
        tool_index = tool_index_offset
        for index, call in enumerate(calls, 1 + tool_index_offset):
            control.require_running()
            run.budget.require_continue()
            trace_id = state.trace.begin_call(str(step.id), call.id) if state.trace else None
            name = call.function.name
            completed = None
            if blocked:
                outcome = ActionOutcome("unknown", "blocked_by_prior_action")
            elif not route.tools_enabled:
                outcome = ActionOutcome("unknown", "retail_unavailable")
            elif route.database_only and name not in DATABASE_TOOLS:
                outcome = ActionOutcome("unknown", "unknown_tool")
            elif name == "retail_sales":
                prepared = prepare_retail_call(call, route.retail_binding)
                try:
                    todo_id = run.admit_query(prepared)
                except TodoRejected as error:
                    outcome = ActionOutcome("retail", error.code)
                else:
                    tool_index += 1
                    result = await control.perform(
                        lambda prepared=prepared, index=tool_index: self._controlled_query(
                            control, step, index, prepared, run, emit, counted=admitted
                        ),
                        timeout_s=8,
                    )
                    outcome = run.observe_query(prepared, result, str(step.id), todo_id)
            elif name in DATABASE_TOOLS and run.plan.version:
                outcome = ActionOutcome("database", "database_plan_conflict")
            elif name in DATABASE_TOOLS:
                if route.database_enabled:
                    if not admitted:
                        run.budget.start_tool()
                    if name == DATABASE_QUERY:
                        tool_index += 1
                        key = (name, call.function.arguments)
                        run.stop.require_query(key)
                        run.stop.start_query(key)
                outcome, completed = await self._database_action(
                    state,
                    step,
                    call,
                    tool_index,
                    route,
                    control,
                    emit,
                    last=True,
                )
            elif state.hybrid and state.hybrid.owns_tool(name):
                if not admitted:
                    run.budget.start_tool()
                try:
                    data, completed = await state.hybrid.tool(call)
                    if name == "run_dynamic_workflow":
                        state.workflow_script_failure = None
                    outcome = ActionOutcome(
                        "unknown",
                        "ok",
                        ok=True,
                        progress=True,
                        observation=json_bytes(data).decode(),
                    )
                except (WorkflowError, ModelError, ValueError, RecursionError) as error:
                    code = str(error) if isinstance(error, WorkflowError) else "workflow_invalid"
                    outcome = ActionOutcome("unknown", code)
                    if name == "run_dynamic_workflow" and code == "script_failed":
                        state.workflow_script_failure = code
                        outcome = ActionOutcome(
                            "unknown",
                            code,
                            observation=json_bytes(
                                {
                                    "status": "error",
                                    "code": code,
                                    "nextAction": SCRIPT_REPAIR_INSTRUCTION,
                                }
                            ).decode(),
                        )
            elif name in {"todo_write", "submit_analysis"}:
                try:
                    action = run.parse(call)
                except (ValueError, RecursionError):
                    outcome = parse_failure(name)
                else:
                    outcome = run.apply(action, step.index, counted=admitted)
            else:
                outcome = ActionOutcome("unknown", "unknown_tool")

            state.record_tool_result(
                step, ToolResult(call.id, "ok" if outcome.ok else "error", run.observation(outcome))
            )
            if state.trace and trace_id:
                state.trace.finish(trace_id, "completed" if outcome.ok else "failed")
            emit(run.action_event(str(step.id), index, outcome))
            if outcome.kind == "database" and outcome.code == "retail_query_timeout":
                raise AutonomyStopped("execution_timeout")
            if completed is not None:
                return completed
            if outcome.submission is not None:
                channel, product = outcome.submission
                export = (
                    ExportCandidate(UUID(product.step_id), product.tool_call_id, product.result)
                    if product
                    else None
                )
                return RunCompleted(
                    status="completed",
                    finalAnswer=render_answer(channel, product),
                    file=build_analysis_file(export, control.id),
                )
            if not blocked:
                run.stop.record(ok=outcome.ok, progress=outcome.progress)
            blocked = not outcome.ok
        return None

    async def _database_action(
        self,
        state: AgentState,
        step: Step,
        call: ToolCall,
        index: int,
        route: RunRoute,
        control: ToolControl,
        emit: EmitProgress,
        *,
        last: bool,
    ) -> tuple[ActionOutcome, RunCompleted | None]:
        binding = route.retail_binding
        if not route.database_enabled or binding is None:
            return ActionOutcome("database", "retail_unavailable"), None
        if call.function.name == SUBMIT_DATABASE_RESULT:
            if not last:
                return ActionOutcome("database", "invalid_batch"), None
            try:
                submission = SubmitDatabaseResult.model_validate(
                    parse_tool_arguments(call.function.arguments)
                )
            except (ValueError, RecursionError):
                return ActionOutcome("database", "invalid_parameters"), None
            result = state.database_results.get(submission.result_id)
            if result is None:
                return ActionOutcome("database", "unknown_result"), None
            return ActionOutcome(
                "database", "published", ok=True, observation='{"status":"ok"}'
            ), RunCompleted(
                status="completed",
                finalAnswer=result.answer(),
                file=AnalysisFileNone(status="none"),
            )

        step_id = str(step.id)
        emit(
            ToolStarted(
                type="tool.started",
                payload=ToolStartedPayload(
                    stepId=step_id,
                    toolCallId=call.id,
                    toolIndex=index,
                    toolKind="database_query",
                    params=None,
                    inputPreview=database_input_preview(call),
                ),
            )
        )
        state.latest_database_result = None
        result = await control.perform(lambda: query_database(call, binding, control), timeout_s=8)
        control.require_running()
        if isinstance(result, str):
            emit(
                ToolFinished(
                    type="tool.finished",
                    payload=ToolFailedPayload(
                        stepId=step_id,
                        toolCallId=call.id,
                        toolIndex=index,
                        status="error",
                        errorCode=result,
                        resultPreview=json_bytes({"status": "error", "code": result}).decode(),
                    ),
                )
            )
            return ActionOutcome("database", result), None
        payload = (
            ToolSucceededPayload(
                stepId=step_id,
                toolCallId=call.id,
                toolIndex=index,
                status="ok",
                rowCount=len(result.rows),
                resultPreview=result.observation(include_result_id=False),
            )
            if result.rows
            else ToolEmptyPayload(
                stepId=step_id,
                toolCallId=call.id,
                toolIndex=index,
                status="empty",
                rowCount=0,
                resultPreview=result.observation(include_result_id=False),
            )
        )
        emit(ToolFinished(type="tool.finished", payload=payload))
        state.database_results[result.id] = result
        state.latest_database_result = result
        return ActionOutcome(
            "database", "ok", ok=True, progress=True, observation=result.observation()
        ), None

    async def _controlled_query(
        self,
        control: ToolControl,
        step: Step,
        index: int,
        prepared: PreparedRetailCall,
        run: ControlledRun,
        emit: EmitProgress,
        *,
        counted: bool = False,
    ) -> RetailQueryResult:
        run.start_query(prepared, counted=counted)
        emit(
            ToolStarted(
                type="tool.started",
                payload=ToolStartedPayload(
                    stepId=str(step.id),
                    toolCallId=prepared.tool_call_id,
                    toolIndex=index,
                    toolKind=prepared.tool_kind,
                    params=prepared.params,
                    inputPreview=prepared.params.model_dump_json(by_alias=True)
                    if prepared.params
                    else None,
                ),
            )
        )
        result = await self.retail_query(prepared, control)
        control.require_running()
        if result.status == "ok" and not 1 <= len(result.rows) <= RUN_STREAM_LIMITS["fileRows"]:
            assert prepared.params is not None
            result = RetailQueryResult(
                "error",
                prepared.params.dimension,
                prepared.params,
                error_code="retail_query_failed",
            )
        emit(
            ToolFinished(
                type="tool.finished",
                payload=self._tool_finished(step, index, prepared.tool_call_id, result),
            )
        )
        return result

    async def _invoke_model(self, step, request, route, context, control, budget, emit=None):
        from compass_agent.execution_context import recorded
        from compass_agent.schemas import CallResponse

        return await recorded(
            "model",
            f"model:{step.id}",
            {
                "request": request.model_dump(mode="json", exclude={"continuation_token"}),
                "provider": str(route.provider_id),
                "binding": route.binding_version,
            },
            lambda: self._invoke_model_live(step, request, route, context, control, budget, emit),
            CallResponse,
            budget=budget,
        )

    async def _invoke_model_live(
        self,
        step: Step,
        request: GenerateInput,
        route: RunRoute,
        context: TrustedContext,
        control: ToolControl,
        budget: AutonomyBudget | None,
        emit: EmitProgress | None = None,
    ):
        preparing: set[int] = set()

        def publish(index: int, status: Literal["preparing", "prepared"]) -> None:
            if emit is None:
                return
            payload = RunToolPreparation(stepId=str(step.id), toolIndex=index, status=status)
            emit(
                StreamExtension(
                    type="stream.extension",
                    payload=RunExtensionPayload(
                        name="compass.tool.preparation",
                        version=1,
                        required=False,
                        data=payload.model_dump(mode="json", by_alias=True),
                    ),
                )
            )

        async def project_delta(event: RuntimeDelta) -> None:
            from compass_agent.execution_context import current_execution, execution_path

            journal = current_execution.get()
            if (
                journal
                and isinstance(event, TextDeltaEvent)
                and execution_path.get().startswith("root/model:")
            ):
                await journal.text_delta(event.text)
            if emit is None or not isinstance(event, ToolDeltaEvent):
                return
            index = event.index + 1
            if 1 <= index <= RUN_STREAM_LIMITS["toolsPerStep"] and index not in preparing:
                preparing.add(index)
                publish(index, "preparing")

        try:
            # Routing leaves the request-scoped ModelService on its classifier stage.
            # Reset it before prepare() creates the logical generation observation.
            self.models.stage = "inference"
            prepared = await self.models.prepare(
                step.model_call_id,
                route.provider_id,
                request,
                context,
                deadline=control.phase_deadline or control.deadline_at,
                expected_binding_version=route.binding_version,
            )
            result = await self.models.run(
                prepared,
                request,
                emit=project_delta if request.stream else None,
                logical_policy=LogicalPolicy(max_attempts=2),
                tool_output_validation="agent_dispatch",
                **({"attempt_budget": budget} if budget is not None else {}),
            )
            for index in sorted(preparing):
                publish(index, "prepared")
            return result
        except ModelInvocationCanceled as error:
            raise PhaseCanceled(cleanup_confirmed=error.cleanup_confirmed) from None

    @staticmethod
    def _require_complete(result) -> None:
        if result.error_code == "resource_cleanup_failed":
            raise ResourceUnconfirmed("model cleanup unconfirmed")
        if result.status != "completed":
            if result.status == "incomplete":
                raise RunFailure("model_incomplete")
            raise RunFailure("model_failed")
        expected = "tool_calls" if result.tool_calls else "stop"
        if result.finish_reason != expected:
            raise RunFailure("model_incomplete")

    @staticmethod
    def _final_answer(value: str) -> str:
        answer = value.strip()
        if not answer or len(json_bytes(answer)) > RUN_STREAM_LIMITS["answerBytes"]:
            raise RunFailure("model_incomplete")
        return answer

    @staticmethod
    def _model_error(code: str) -> RunError:
        if code in {
            "model_unavailable",
            "route_binding_missing",
            "chat_model_not_supported",
            "capability_not_supported",
        }:
            return "model_unavailable"
        return "model_failed"

    @staticmethod
    def _tool_finished(
        step: Step,
        tool_index: int,
        tool_call_id: str,
        outcome: RetailQueryResult,
    ):
        common = {
            "stepId": str(step.id),
            "toolCallId": tool_call_id,
            "toolIndex": tool_index,
            "resultPreview": retail_observation(outcome),
        }
        if outcome.status == "ok":
            return ToolSucceededPayload(**common, status="ok", rowCount=len(outcome.rows))
        if outcome.status == "empty":
            return ToolEmptyPayload(**common, status="empty", rowCount=0)
        return ToolFailedPayload(
            **common,
            status="error",
            errorCode=outcome.error_code or "retail_query_failed",
        )

    @staticmethod
    def _finish_step(
        step: Step,
        status: Literal["completed", "failed", "canceled"],
        emit: EmitProgress,
    ) -> None:
        if step.status != "running":
            return
        step.status = status
        emit(
            StepFinished(
                type="step.finished",
                payload=StepFinishedPayload(stepId=str(step.id), status=status),
            )
        )

    def _close_open_step(
        self,
        state: AgentState | None,
        status: Literal["failed", "canceled"],
        emit: EmitProgress,
    ) -> None:
        if state is not None and state.steps:
            self._finish_step(state.steps[-1], status, emit)
