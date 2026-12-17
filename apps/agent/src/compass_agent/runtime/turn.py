"""Bind task completion and tools to the generic Harness loop."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import TYPE_CHECKING

from compass_agent.harness.contracts import RepeatStep, RunFailure
from compass_agent.harness.executor import AgentExecutor
from compass_agent.runtime.context import (
    AgentDefinition,
    RunRoute,
    generate_input,
)
from compass_agent.runtime.session import RuntimeSession
from compass_agent.runtime.task_state import TaskState
from compass_agent.schemas import (
    RUN_STREAM_LIMITS,
    AnalysisFileNone,
    ChatMessage,
    RunCompleted,
    RunProgressEvent,
    RunResult,
    TrustedContext,
)
from compass_agent.tools.contracts import (
    ToolControl,
)

if TYPE_CHECKING:
    from compass_agent.workflows.assets import WorkflowAssets
    from compass_agent.workflows.drafts import WorkflowDrafts


EmitProgress = Callable[[RunProgressEvent], None]


class RuntimeTurn(AgentExecutor):
    definition: AgentDefinition
    workflow_assets: WorkflowAssets | None = None
    workflow_drafts: WorkflowDrafts | None = None

    async def execute_turn(
        self,
        state: TaskState,
        route: RunRoute,
        context: TrustedContext,
        control: ToolControl,
        controlled: RuntimeSession | None,
        emit: EmitProgress,
        *,
        publish_text: bool = True,
        max_steps: int | None = None,
    ) -> RunResult:
        from compass_agent.execution_context import current_execution, execution_path

        journal = current_execution.get()
        managed = bool(getattr(journal, "context_binding", None)) and route.deliverable in (
            "business_qa",
            "data_analysis",
            "dashboard",
            "business_report",
        )
        structured_delivery = (
            managed
            and route.deliverable != "business_qa"
            and "/subagent:" not in execution_path.get()
        )
        if controlled and journal:
            journal.state_providers[execution_path.get()] = controlled.checkpoint_state
        budget = controlled.budget if controlled else None
        repaired = False
        next_phase = None
        original_messages = list(state.messages)
        question = next(
            (m.content or "" for m in reversed(original_messages) if m.role == "user"), ""
        )
        if (
            getattr(journal, "context_binding", None)
            and journal.context_binding.get("registry")
            and "/subagent:" not in execution_path.get()
        ):
            from compass_agent.semantic.clarification import continue_selected_result
            from compass_agent.semantic.service import RegistryTools

            registry_tools = RegistryTools(journal, context)
            if journal.approved_proposals and (
                continuation := await continue_selected_result(registry_tools)
            ):
                return continuation

        def begin_phase(phase, correction=None, analysis=None):
            nonlocal next_phase
            next_phase = phase
            facts = [
                {
                    "tool": call.function.name,
                    "callId": call.id,
                    "status": result.status,
                    "observation": result.observation_json,
                }
                for previous in state.steps
                for call, result in zip(previous.tool_calls, previous.tool_results, strict=False)
            ]
            material = {"question": question, "observations": facts}
            if phase == "generate" and structured_delivery:
                from compass_agent.context_runtime.delivery import accepted_views

                material["acceptedViews"] = accepted_views(state)
            if analysis:
                material["analysis"] = analysis
            if correction:
                material["formatCorrection"] = correction
            state.messages = [
                *original_messages[:-1],
                ChatMessage(role="user", content=json.dumps(material, ensure_ascii=False)),
            ]
            state.continuation_token = None

        def prepare():
            request = generate_input(
                self.definition,
                state.messages,
                state.continuation_token,
                route,
                controlled=controlled is not None,
                defer_budget=managed,
            )
            if state.tools is not None:
                request = request.model_copy(update={"tools": state.tools.definitions()})
            if managed:
                journal.context_questions[execution_path.get()] = question
                if not state.continuation_token:
                    if next_phase is not None:
                        journal.context_phase = next_phase
                    elif not request.tools:
                        journal.context_phase = "generate"
                        if structured_delivery:
                            begin_phase("generate")
                            request = request.model_copy(update={"messages": state.messages})
                    elif route.requires_plan and any(
                        t.function.name == "todo_write" for t in request.tools
                    ):
                        journal.context_phase = "plan"
                    else:
                        journal.context_phase = "query"
            return request, None

        async def finish_delivery(step, text):
            from compass_agent.context_runtime.delivery import complete_delivery, query_observations

            registry = journal.context_binding.get("registry")
            completed = complete_delivery(
                route.deliverable,
                text,
                state,
                step,
                journal,
                allow_verified_report=repaired and bool(registry),
            )
            if registry:
                from compass_agent.semantic.service import RegistryTools

                await RegistryTools(journal, context).report_references(
                    query_observations(state).values()
                )
            return completed

        async def handle(step, result, prepared):
            nonlocal repaired
            calls = tuple(result.tool_calls)
            if state.trace:
                state.trace.bind_calls(str(step.id), calls, ())
            if not calls:
                control.require_running()
                if managed and journal.context_phase == "plan":
                    begin_phase("query")
                    return RepeatStep()
                if managed and route.deliverable != "business_qa":
                    if journal.context_phase != "generate":
                        observed = any(
                            call.function.name in {"database_query", "query_metric"}
                            and observation.status == "ok"
                            for prior in state.steps
                            for call, observation in zip(
                                prior.tool_calls, prior.tool_results, strict=False
                            )
                        )
                        if (
                            route.deliverable == "data_analysis"
                            and observed
                            and journal.context_phase == "query"
                        ):
                            begin_phase("analyze")
                        else:
                            begin_phase(
                                "generate",
                                analysis=result.text
                                if journal.context_phase == "analyze"
                                else None,
                            )
                        return RepeatStep()
                    if route.deliverable == "dashboard" and not any(
                        call.function.name in {"database_query", "query_metric"}
                        and observation.status == "ok"
                        for prior in state.steps
                        for call, observation in zip(
                            prior.tool_calls, prior.tool_results, strict=False
                        )
                    ):
                        return RunCompleted(
                            status="completed",
                            finalAnswer="本次没有取得可用于看板的授权数据。请确认数据连接和指标范围后重试。",
                            file=AnalysisFileNone(status="none"),
                        )
                    try:
                        return await finish_delivery(step, result.text)
                    except ValueError as error:
                        if repaired:
                            raise RunFailure("model_incomplete") from None
                        repaired = True
                        from compass_agent.context_runtime.delivery import validation_feedback
                        from compass_agent.prompt_assets import prompt_text

                        begin_phase(
                            "generate",
                            {
                                "instruction": prompt_text("support/delivery/repair.md"),
                                "validation": validation_feedback(error),
                            },
                        )
                        return RepeatStep()
                answer = self._final_answer(result.text)
                if managed and journal.context_binding.get("registry"):
                    from compass_agent.context_runtime.delivery import query_observations
                    from compass_agent.semantic.receipts import with_scope

                    answer = with_scope(
                        answer,
                        query_observations(state),
                        RUN_STREAM_LIMITS["answerBytes"],
                    )
                candidate = RunCompleted(
                    status="completed",
                    finalAnswer=answer,
                    file=AnalysisFileNone(status="none"),
                )
                return candidate
            if len(calls) > RUN_STREAM_LIMITS["toolsPerStep"]:
                raise RunFailure("model_incomplete")
            if not controlled and max_steps is not None and step.index >= max_steps:
                raise RunFailure("step_limit")
            return None

        async def dispatch(step, request):
            if state.tools is None:
                raise RunFailure("internal_error")
            waiting = await state.tools.dispatch(step, request.tools)
            # The provider's native continuation accepts tool observations only. Start a
            # fresh frame when the owner has spoken, so their answer has the user role.
            if (
                managed
                and not waiting
                and any(
                    choice.get("kind") == "semantic_choice" and choice.get("stepId") == str(step.id)
                    for choice in journal.approved_proposals
                )
            ):
                begin_phase("query")
            return waiting

        async def handle_incomplete(step, result):
            nonlocal repaired
            if result.error_code == "empty_output":
                return None
            if (
                not structured_delivery
                or journal.context_phase != "generate"
                or result.error_code
                not in {"invalid_json", "schema_validation_failed", "output_truncated"}
            ):
                return None
            if repaired:
                if route.deliverable in {
                    "business_report",
                    "data_analysis",
                } and journal.context_binding.get("registry"):
                    try:
                        return await finish_delivery(step, None)
                    except ValueError:
                        return None
                return None
            from compass_agent.prompt_assets import prompt_text

            repaired = True
            begin_phase("generate", prompt_text("support/delivery/repair.md"))
            return RepeatStep()

        return await self.execute_tools(
            state,
            route,
            context,
            control,
            emit,
            prepare,
            handle,
            dispatch,
            budget=budget,
            publish_text=publish_text,
            model_timeout=25,
            handle_incomplete=handle_incomplete,
        )
