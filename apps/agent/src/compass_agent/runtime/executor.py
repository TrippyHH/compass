"""Finite ReAct runner for one authorized analysis Run."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Literal
from uuid import UUID, uuid4, uuid5

from compass_agent.llm.policy import LogicalPolicy
from compass_agent.models.errors import ModelError
from compass_agent.models.service import ModelInvocationCanceled, ModelService
from compass_agent.routing.service import RoutingService, SelectedRoute
from compass_agent.runtime.artifact import (
    ExportCandidate,
    build_analysis_file,
    select_export_candidate,
)
from compass_agent.runtime.autonomy import AutonomyBudget, AutonomyLimits, AutonomyStopped
from compass_agent.runtime.context import (
    AgentDefinition,
    ContextLimit,
    RunRoute,
    generate_input,
    initial_messages,
)
from compass_agent.runtime.control import (
    PhaseCanceled,
    ResourceUnconfirmed,
    RunControl,
    StopRequested,
)
from compass_agent.runtime.controlled_run import (
    ActionOutcome,
    ControlledRun,
    parse_failure,
    plan_request,
)
from compass_agent.runtime.database_query import (
    DATABASE_QUERY,
    SUBMIT_DATABASE_RESULT,
    DatabaseResult,
    SubmitDatabaseResult,
    database_request,
    query_database,
)
from compass_agent.runtime.plan import CompleteTodo, TodoRejected
from compass_agent.runtime.retail import (
    PreparedRetailCall,
    RetailQueryResult,
    binding_for,
    failed_retail_result,
    parse_tool_arguments,
    prepare_retail_call,
    query_retail,
    retail_observation,
)
from compass_agent.runtime.stream import json_bytes
from compass_agent.runtime.verifier import render_answer
from compass_agent.schemas import (
    RUN_STREAM_LIMITS,
    AnalysisFileNone,
    AnalysisRunInput,
    ChatCallInput,
    ChatMessage,
    GenerateInput,
    RunCompleted,
    RunError,
    RunFailed,
    RunProgressEvent,
    RunResult,
    RunRouted,
    RunRoutedPayload,
    StepFinished,
    StepFinishedPayload,
    StepStarted,
    StepStartedPayload,
    ToolCall,
    ToolEmptyPayload,
    ToolFailedPayload,
    ToolFinished,
    ToolStarted,
    ToolStartedPayload,
    ToolSucceededPayload,
    TrustedContext,
)
from compass_agent.settings import AutonomyModelProfile, Settings

StepStatus = Literal["running", "completed", "failed", "canceled"]
EmitProgress = Callable[[RunProgressEvent], None]
RetailQuery = Callable[[PreparedRetailCall, RunControl], Awaitable[RetailQueryResult]]


DATABASE_TOOLS = {DATABASE_QUERY, SUBMIT_DATABASE_RESULT}
SUBMISSIONS = {"submit_analysis", SUBMIT_DATABASE_RESULT}


class RunFailure(Exception):
    def __init__(self, code: RunError):
        self.code: RunError = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class ToolResult:
    tool_call_id: str
    status: Literal["ok", "empty", "error"]
    observation_json: str = field(repr=False)


@dataclass(slots=True)
class Step:
    id: UUID
    index: int
    model_call_id: UUID
    status: StepStatus = "running"
    tool_calls: tuple[ToolCall, ...] = field(default=(), repr=False)
    tool_results: list[ToolResult] = field(default_factory=list, repr=False)


@dataclass(slots=True)
class AgentState:
    messages: list[ChatMessage] = field(repr=False)
    steps: list[Step] = field(default_factory=list)
    continuation_token: str | None = field(default=None, repr=False)
    export_candidate: ExportCandidate | None = field(default=None, repr=False)
    database_results: dict[str, DatabaseResult] = field(default_factory=dict, repr=False)
    latest_database_result: DatabaseResult | None = field(default=None, repr=False)

    def start_step(self, index: int) -> Step:
        step = Step(id=uuid4(), index=index, model_call_id=uuid4())
        self.steps.append(step)
        return step

    def record_tool_result(self, step: Step, result: ToolResult) -> None:
        position = len(step.tool_results)
        if position >= len(step.tool_calls) or step.tool_calls[position].id != result.tool_call_id:
            raise RunFailure("internal_error")
        step.tool_results.append(result)
        self.messages.append(
            ChatMessage(
                role="tool",
                tool_call_id=result.tool_call_id,
                content=result.observation_json,
            )
        )


class AgentExecutor:
    def __init__(
        self,
        models: ModelService,
        routing: RoutingService,
        settings: Settings,
        *,
        definition: AgentDefinition | None = None,
        retail_query: RetailQuery = query_retail,
        autonomy_profiles: tuple[AutonomyModelProfile, ...] | None = None,
        autonomy_limits: AutonomyLimits | None = None,
    ):
        self.models = models
        self.routing = routing
        self.settings = settings
        self.definition = definition or AgentDefinition()
        self.retail_query = retail_query
        self.autonomy_profiles = autonomy_profiles
        self.autonomy_limits = autonomy_limits or AutonomyLimits()

    async def run(
        self,
        command: AnalysisRunInput,
        context: TrustedContext,
        control: RunControl,
        emit: EmitProgress,
    ) -> RunResult:
        state: AgentState | None = None
        plan_prefix = plan_request(command.question)
        explicit_plan = plan_prefix is not None or command.constraints.plan == "required"
        step_limit = min(self.autonomy_limits.steps, command.constraints.max_steps)
        controlled = (
            ControlledRun(
                command.question,
                self.autonomy_profiles or (),
                replace(self.autonomy_limits, steps=step_limit),
                require_plan=explicit_plan,
            )
            if self.autonomy_profiles is not None or explicit_plan
            else None
        )
        budget = controlled.budget if controlled else None
        stop_reason: str | None = None
        candidate: RunResult = RunFailed(status="failed", errorCode="internal_error")
        try:
            if explicit_plan and self.autonomy_profiles is None:
                raise AutonomyStopped("autonomy_disabled")
            question = command.question
            if plan_prefix:
                question = question.strip()[plan_prefix.end() :] or question
            preset_periods = controlled.preset_periods if controlled else None
            ad_hoc = not explicit_plan and database_request(question)
            selected = await control.perform(
                lambda: self._select_route(
                    command,
                    context,
                    control,
                    budget,
                    question,
                    classroom_route=bool(preset_periods) or ad_hoc,
                )
            )
            route = self._run_route(selected, context, planned=bool(explicit_plan), ad_hoc=ad_hoc)
            state = AgentState(
                initial_messages(
                    self.definition,
                    command,
                    route,
                    controlled=controlled is not None,
                    preset_periods=preset_periods,
                )
            )
            emit(
                RunRouted(
                    type="run.routed",
                    payload=RunRoutedPayload(
                        providerId=str(route.provider_id),
                        modelLabel=route.model_label,
                        sceneId=route.scene_id,
                        toolsEnabled=route.tools_enabled,
                    ),
                )
            )

            if explicit_plan and not route.tools_enabled:
                if selected.provider.capabilities.tools.state != "supported":
                    raise AutonomyStopped("retail_model_tools_unsupported")
                raise AutonomyStopped("retail_connection_unavailable")

            for index in range(1, step_limit + 1):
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
                )
                result = await control.perform(
                    lambda step=step, request=request: self._invoke_model(
                        step, request, route, context, control, budget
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
                if not calls:
                    answer = (
                        controlled.ordinary_answer(
                            result.text, scene_id=route.scene_id, tools_enabled=route.tools_enabled
                        )
                        if controlled
                        else self._final_answer(result.text)
                    )
                    control.require_running()
                    candidate = RunCompleted(
                        status="completed",
                        finalAnswer=answer,
                        file=build_analysis_file(state.export_candidate, control.id),
                    )
                    self._finish_step(step, "completed", emit)
                    break
                if len(calls) > RUN_STREAM_LIMITS["toolsPerStep"]:
                    raise RunFailure("model_incomplete")
                if not controlled and index == step_limit:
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
                if controlled:
                    completed = await self._controlled_actions(
                        state, step, route, control, controlled, emit
                    )
                    self._finish_step(step, "completed", emit)
                    if completed is not None:
                        control.require_running()
                        candidate = completed
                        break
                    continue
                completed = await self._ordinary_actions(state, step, route, control, emit)
                self._finish_step(step, "completed", emit)
                if completed is not None:
                    candidate = completed
                    break
            else:  # pragma: no cover - the sixth-step branch above is authoritative
                raise RunFailure("step_limit")
        except StopRequested:
            self._close_open_step(state, "canceled", emit)
        except (AutonomyStopped, TimeoutError) as error:
            self._close_open_step(state, "failed", emit)
            stop_reason = (
                error.reason if isinstance(error, AutonomyStopped) else "execution_timeout"
            )
            code: RunError = "internal_error"
            if stop_reason == "execution_timeout":
                code = "run_timeout"
            elif stop_reason == "max_steps":
                code = "step_limit"
            elif stop_reason == "model_budget_unavailable":
                code = "model_unavailable"
            candidate = RunFailed(status="failed", errorCode=code)
        except ContextLimit:
            self._close_open_step(state, "failed", emit)
            candidate = RunFailed(status="failed", errorCode="context_limit")
        except ResourceUnconfirmed:
            control.mark_cleanup_unconfirmed()
            self._close_open_step(state, "canceled", emit)
        except RunFailure as error:
            self._close_open_step(state, "failed", emit)
            candidate = RunFailed(status="failed", errorCode=error.code)
        except ModelError as error:
            self._close_open_step(state, "failed", emit)
            candidate = RunFailed(status="failed", errorCode=self._model_error(error.code))
        except Exception:
            self._close_open_step(state, "failed", emit)
            candidate = RunFailed(status="failed", errorCode="internal_error")
        result = control.commit(candidate)
        if controlled:
            if result.status == "failed":
                stop_reason = (
                    "deadline"
                    if control.stop_reason == "deadline"
                    else stop_reason or controlled.budget.reason
                )
            emit(controlled.result_event(result, stop_reason))
        return result

    async def _ordinary_actions(
        self,
        state: AgentState,
        step: Step,
        route: RunRoute,
        control: RunControl,
        emit: EmitProgress,
    ) -> RunCompleted | None:
        calls = step.tool_calls
        for tool_index, call in enumerate(calls, start=1):
            control.require_running()
            if call.function.name in DATABASE_TOOLS:
                outcome, completed = await self._database_action(
                    state,
                    step,
                    call,
                    tool_index,
                    route,
                    control,
                    emit,
                    last=tool_index == len(calls),
                )
                state.record_tool_result(
                    step,
                    ToolResult(
                        call.id,
                        "ok" if outcome.ok else "error",
                        outcome.observation or json_bytes({"error": outcome.code}).decode(),
                    ),
                )
                if completed is not None:
                    return completed
                continue
            prepared = prepare_retail_call(call, route.retail_binding)
            emit(
                ToolStarted(
                    type="tool.started",
                    payload=ToolStartedPayload(
                        stepId=str(step.id),
                        toolCallId=call.id,
                        toolIndex=tool_index,
                        toolKind=prepared.tool_kind,
                        params=prepared.params,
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
            tool_result = ToolResult(
                tool_call_id=call.id,
                status=outcome.status,
                observation_json=retail_observation(outcome),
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
        control: RunControl,
        run: ControlledRun,
        emit: EmitProgress,
    ) -> RunCompleted | None:
        calls = step.tool_calls
        final_step = step.index == run.budget.limits.steps
        if final_step:
            if calls[-1].function.name not in SUBMISSIONS:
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
        invalid_batch = any(call.function.name in SUBMISSIONS for call in calls[:-1])
        if invalid_batch:
            outcome = ActionOutcome("submit", "invalid_batch")
            for index, call in enumerate(calls, 1):
                state.record_tool_result(
                    step, ToolResult(call.id, "error", run.observation(outcome))
                )
                emit(run.action_event(str(step.id), index, outcome))
            run.stop.record(ok=False, progress=False)
            return None

        blocked = False
        tool_index = 0
        for index, call in enumerate(calls, 1):
            control.require_running()
            run.budget.require_continue()
            name = call.function.name
            completed = None
            if blocked:
                outcome = ActionOutcome("unknown", "blocked_by_prior_action")
            elif not route.tools_enabled:
                outcome = ActionOutcome("unknown", "retail_unavailable")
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
                            control, step, index, prepared, run, emit
                        ),
                        timeout_s=8,
                    )
                    outcome = run.observe_query(prepared, result, str(step.id), todo_id)
            elif name in DATABASE_TOOLS:
                if route.database_enabled:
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
            elif name in {"todo_write", "submit_analysis"}:
                try:
                    action = run.parse(call)
                except (ValueError, RecursionError):
                    outcome = parse_failure(name)
                else:
                    outcome = run.apply(action, step.index)
            else:
                outcome = ActionOutcome("unknown", "unknown_tool")

            state.record_tool_result(
                step, ToolResult(call.id, "ok" if outcome.ok else "error", run.observation(outcome))
            )
            emit(run.action_event(str(step.id), index, outcome))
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
        control: RunControl,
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
            )
            if result.rows
            else ToolEmptyPayload(
                stepId=step_id, toolCallId=call.id, toolIndex=index, status="empty", rowCount=0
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
        control: RunControl,
        step: Step,
        index: int,
        prepared: PreparedRetailCall,
        run: ControlledRun,
        emit: EmitProgress,
    ) -> RetailQueryResult:
        run.start_query(prepared)
        emit(
            ToolStarted(
                type="tool.started",
                payload=ToolStartedPayload(
                    stepId=str(step.id),
                    toolCallId=prepared.tool_call_id,
                    toolIndex=index,
                    toolKind=prepared.tool_kind,
                    params=prepared.params,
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

    async def _select_route(
        self,
        command: AnalysisRunInput,
        context: TrustedContext,
        control: RunControl,
        budget: AutonomyBudget | None,
        question: str,
        *,
        classroom_route: bool,
    ) -> SelectedRoute:
        routing_command = ChatCallInput(
            call_id=uuid5(control.id, "routing"),
            main_model=command.selection,
            input=GenerateInput(messages=[ChatMessage(role="user", content=question)]),
        )
        try:
            return await self.routing.select_route(
                routing_command,
                context,
                deadline=control.deadline_at,
                check=control.require_running,
                **({"attempt_budget": budget} if budget is not None else {}),
                **({"retail_plan_preset": True} if classroom_route else {}),
            )
        except ModelInvocationCanceled as error:
            raise PhaseCanceled(cleanup_confirmed=error.cleanup_confirmed) from None

    def _run_route(
        self, selected: SelectedRoute, context: TrustedContext, *, planned: bool, ad_hoc: bool
    ) -> RunRoute:
        capabilities = selected.provider.capabilities
        retail = None
        if (
            not selected.off_topic
            and (selected.features.response_mode == "answer" or planned or ad_hoc)
            and capabilities.tools.state == "supported"
        ):
            retail = binding_for(self.settings, context)
        return RunRoute(
            provider_id=selected.provider.id,
            binding_version=selected.provider.binding_version,
            model_label=selected.provider.alias,
            scene_id=selected.intent.scene_id,
            route_prompt=selected.prompt,
            stream=capabilities.stream.state == "supported",
            thinking=capabilities.thinking.state == "supported",
            retail_binding=retail,
            database_enabled=retail is not None and not planned,
            database_only=retail is not None and ad_hoc,
        )

    async def _invoke_model(
        self,
        step: Step,
        request: GenerateInput,
        route: RunRoute,
        context: TrustedContext,
        control: RunControl,
        budget: AutonomyBudget | None,
    ):
        async def discard_delta(_event) -> None:
            return None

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
            return await self.models.run(
                prepared,
                request,
                emit=discard_delta if request.stream else None,
                logical_policy=LogicalPolicy(max_attempts=2),
                tool_output_validation="agent_dispatch",
                **({"attempt_budget": budget} if budget is not None else {}),
            )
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
