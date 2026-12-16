"""Compose generic model routing, authorized tools and durable Run execution."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from traceback import extract_tb
from uuid import uuid5

from sqlalchemy.exc import DBAPIError

from compass_agent.harness.autonomy import AutonomyBudget, AutonomyLimits, AutonomyStopped
from compass_agent.harness.context import ContextLimit
from compass_agent.harness.contracts import RunFailure
from compass_agent.harness.verification import (
    RunVerifier,
    VerificationContext,
    VerificationRejected,
    verify_result,
)
from compass_agent.models.errors import ModelError
from compass_agent.models.service import ModelInvocationCanceled, ModelService
from compass_agent.routing.service import RoutingService, SelectedRoute
from compass_agent.runtime.context import AgentDefinition, RunRoute, initial_messages
from compass_agent.runtime.control import RunControl
from compass_agent.runtime.execution_trace import ExecutionTrace
from compass_agent.runtime.schedule_effect import execute_effect
from compass_agent.runtime.session import RuntimeSession
from compass_agent.runtime.task_state import TaskState
from compass_agent.runtime.tool_bindings import RunToolBindings
from compass_agent.runtime.turn import RuntimeTurn
from compass_agent.scheduler.service import ScheduleService
from compass_agent.schemas import (
    AnalysisRunInput,
    ChatCallInput,
    ChatMessage,
    GenerateInput,
    Intent,
    RunCompleted,
    RunError,
    RunExtensionPayload,
    RunFailed,
    RunProgressEvent,
    RunResult,
    RunRouted,
    RunRoutedPayload,
    RunWaiting,
    StreamExtension,
    TrustedContext,
)
from compass_agent.settings import AutonomyModelProfile
from compass_agent.tools.builtin.create_workflow import NAME as CREATE_WORKFLOW
from compass_agent.tools.catalog import definitions as catalog_definitions
from compass_agent.tools.catalog_contracts import CatalogContext
from compass_agent.tools.contracts import (
    PhaseCanceled,
    RegisteredTool,
    ResourceUnconfirmed,
    StopRequested,
    ToolControl,
    ToolRejected,
)
from compass_agent.tools.loader import ToolLoader
from compass_agent.tools.registry import has_catalog_room, validate_catalog

logger = logging.getLogger(__name__)


def _failure_diagnostic(emit, control, stage: str, error: Exception, reason: str) -> None:
    cause = error.orig if isinstance(error, DBAPIError) else error
    logger.error(
        "analysis.run.exception run_id=%s stage=%s exception=%s reason=%s frames=%s",
        control.id,
        stage,
        type(cause).__name__,
        reason,
        [(frame.filename, frame.lineno, frame.name) for frame in extract_tb(error.__traceback__)],
    )
    emit(
        StreamExtension(
            type="stream.extension",
            payload=RunExtensionPayload(
                name="compass.runtime.failure",
                version=1,
                required=False,
                data={"stage": stage, "exceptionType": type(cause).__name__, "reasonCode": reason},
            ),
        )
    )


EmitProgress = Callable[[RunProgressEvent], None]
ToolsProvider = Callable[
    [TrustedContext, ToolControl, EmitProgress], Awaitable[tuple[RegisteredTool, ...]]
]


class RunService(RuntimeTurn):
    def __init__(
        self,
        models: ModelService,
        routing: RoutingService,
        *,
        definition: AgentDefinition | None = None,
        tool_loader: ToolLoader | None = None,
        tools_provider: ToolsProvider | None = None,
        autonomy_profiles: tuple[AutonomyModelProfile, ...] | None = None,
        autonomy_limits: AutonomyLimits | None = None,
        verifiers: tuple[RunVerifier, ...] = (),
        task_verifiers: Mapping[str, tuple[RunVerifier, ...]] | None = None,
        workflow_assets=None,
        workflow_drafts=None,
    ):
        super().__init__(models)
        self.tool_loader = tool_loader or ToolLoader()
        self.schedules: ScheduleService | None = None
        self.routing, self.definition = routing, definition or AgentDefinition()
        self.tools_provider = tools_provider
        self.workflow_assets, self.workflow_drafts = workflow_assets, workflow_drafts
        self.autonomy_profiles = autonomy_profiles
        self.autonomy_limits = autonomy_limits or AutonomyLimits()
        self.verifiers, self.task_verifiers = verifiers, dict(task_verifiers or {})

    async def run(
        self,
        command: AnalysisRunInput,
        context: TrustedContext,
        control: RunControl,
        emit: EmitProgress,
        *,
        verifiers: tuple[RunVerifier, ...] = (),
    ) -> RunResult:
        trace = ExecutionTrace(emit)
        emit = trace.emit
        state: TaskState | None = None
        discovered = None
        limits = self.autonomy_limits
        if command.constraints and command.constraints.max_steps is not None:
            limits = replace(limits, steps=min(limits.steps, command.constraints.max_steps))
        controlled = (
            RuntimeSession(self.autonomy_profiles, limits)
            if self.autonomy_profiles is not None
            else None
        )
        from compass_agent.execution_context import current_execution

        journal = current_execution.get()
        stop_reason: str | None = None
        candidate: RunResult = RunFailed(status="failed", errorCode="internal_error")
        stage = "tool_setup"
        try:
            # Retained user assets are readable, but retired execution contracts are unavailable.
            if command.workflow_asset_ref is not None:
                raise RunFailure("workflow_unavailable")
            discovery = (
                {"defer_catalog_limit": True}
                if self.schedules and journal and journal.schedule_tools
                else {}
            )
            discovered = await control.perform(
                lambda: self.tool_loader.discover(context, control, **discovery)
            )
            provider = self.tools_provider
            provided = (
                await control.perform(lambda: provider(context, control, emit)) if provider else ()
            )
            entries = (*self.definition.tools, *provided)
            snapshot = (
                await control.perform(lambda: asyncio.to_thread(journal.catalog_declarations))
                if journal and self.workflow_assets is not None
                else None
            )
            catalog, declarations, workflow = await self.tool_catalog(
                context, journal, entries, discovered, snapshot
            )
            budget = controlled.budget if controlled else None
            stage = "routing"
            selected = await control.perform(
                lambda: self._select_route(
                    command,
                    context,
                    control,
                    budget,
                    command.question,
                    intent_hint=None,
                )
            )
            stage = "tool_setup"
            capabilities = selected.provider.capabilities
            supported = capabilities.tools.state == "supported"
            route = RunRoute(
                provider_id=selected.provider.id,
                binding_version=selected.provider.binding_version,
                model_label=selected.provider.alias,
                scene_id=selected.intent.scene_id,
                route_prompt=selected.prompt,
                stream=capabilities.stream.state == "supported",
                thinking=capabilities.thinking.state == "supported",
                deepseek=selected.provider.vendor == "deepseek"
                and (journal is None or getattr(journal, "deepseek_thinking", False)),
                tools_enabled=supported and bool(declarations),
                deliverable=selected.deliverable,
                requires_plan=bool(command.constraints and command.constraints.plan == "required"),
                workflow_enabled=bool(workflow and supported),
                schedule_tools_enabled="schedule_read" in catalog.enabled,
            )
            state = TaskState(
                initial_messages(self.definition, command, route, workflow=workflow and supported)
            )
            if "schedule_read" in catalog.enabled:
                guidance = (
                    "定时任务使用 schedule_read 和已授权的 schedule_write。"
                    "先查询目标与版本，不确定名称或时间时请用户明确。"
                    "等待确认与变更成功分开说明，以工具实际回执为准。"
                    if supported
                    else (
                        "此模型缺少工具调用能力。"
                        "遇到定时任务管理请求时，引导用户打开 Web 定时任务页面。"
                    )
                )
                first = state.messages[0]
                state.messages[0] = first.model_copy(
                    update={"content": (first.content or "") + "\n" + guidance}
                )
            state.trace = trace
            bindings = RunToolBindings(
                self,
                state,
                route,
                context,
                control,
                controlled,
                emit,
                self.tool_loader,
                discovered,
                supported,
                entries=entries,
                workflow=workflow,
                catalog=catalog,
            )
            state.tools = bindings
            if workflow and supported:
                await control.perform(lambda: bindings.with_workflows(declarations, snapshot))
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
            hooks = self.verifiers + self.task_verifiers.get(route.scene_id, ()) + verifiers
            stage = "execution"
            candidate = await self.execute_turn(
                state,
                route,
                context,
                control,
                controlled,
                emit,
                publish_text=not hooks,
                max_steps=command.constraints.max_steps if command.constraints else None,
            )
            if isinstance(candidate, RunCompleted):
                candidate = candidate.model_copy(update={"artifacts": list(state.tools.artifacts)})
            if hooks and isinstance(candidate, RunCompleted | RunWaiting):
                stage = "verification"
                proposed = candidate
                try:
                    await control.perform(
                        lambda: verify_result(
                            proposed,
                            VerificationContext(control.id, context, route.scene_id),
                            hooks,
                        )
                    )
                except VerificationRejected:
                    candidate = RunFailed(status="failed", errorCode="internal_error")
                    stop_reason = "verification_rejected"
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
            elif stop_reason in {"token_budget", "cost_budget", "max_tool_calls"}:
                code = "run_budget_exhausted"
            elif stop_reason == "model_budget_unavailable":
                code = "model_unavailable"
            candidate = RunFailed(status="failed", errorCode=code)
        except ToolRejected as error:
            self._close_open_step(state, "failed", emit)
            candidate = RunFailed(
                status="failed",
                errorCode=(
                    "tool_catalog_limit"
                    if error.code == "tool_catalog_limit"
                    else "tool_setup_failed"
                ),
            )
        except ContextLimit:
            self._close_open_step(state, "failed", emit)
            candidate = RunFailed(status="failed", errorCode="context_limit")
        except ResourceUnconfirmed:
            control.mark_cleanup_unconfirmed()
            self._close_open_step(state, "canceled", emit)
        except RunFailure as error:
            self._close_open_step(state, "failed", emit)
            _failure_diagnostic(emit, control, stage, error, error.reason)
            candidate = RunFailed(status="failed", errorCode=error.code)
        except ModelError as error:
            self._close_open_step(state, "failed", emit)
            if error.code in {"intent_invalid", "intent_unavailable"}:
                stop_reason = error.code
            _failure_diagnostic(emit, control, stage, error, error.code)
            code = (
                "workflow_failed"
                if error.code == "workflow_replay_mismatch"
                else self._model_error(error.code)
            )
            candidate = RunFailed(status="failed", errorCode=code)
        except Exception as error:
            self._close_open_step(state, "failed", emit)
            sqlstate = (
                getattr(error.orig, "sqlstate", None) if isinstance(error, DBAPIError) else None
            )
            reason = (
                "database_schema_mismatch"
                if sqlstate in {"42703", "42P01"}
                else "unexpected_exception"
            )
            _failure_diagnostic(emit, control, stage, error, reason)
            candidate = RunFailed(status="failed", errorCode="internal_error")
        finally:
            if discovered is not None:
                await discovered.close()
        result = control.commit(candidate)
        trace.settle(result.status)
        if controlled:
            emit(controlled.result_event(result, stop_reason))
        return result

    async def tool_catalog(self, context, journal, entries, discovered, snapshot):
        capabilities = set(self.definition.builtin_tools)
        schedules = self.schedules if journal and journal.schedule_tools else None
        if schedules:
            capabilities |= await self.schedule_capabilities(context, journal, snapshot)
        # 仅在当前 Run 已绑定企业语义 Registry 时按实时授权装配语义工具能力
        # （未开通工作区保持零回归）
        sem_read = sem_query = sem_propose = sem_govern = False
        if journal is not None and getattr(journal, "semantic_registry", None) is not None:
            grants = getattr(journal, "capability_grants", None) or {}
            # 严格 Fail-Closed：缺失或非 True 的语义能力标志绝不放行对应工具
            sem_read = grants.get("semanticsRead") is True
            sem_query = grants.get("semanticsQuery") is True
            sem_propose = (
                grants.get("semanticsDraft") is True or grants.get("semanticsManage") is True
            )
            sem_govern = (
                grants.get("semanticsManage") is True or grants.get("semanticsApprove") is True
            )
            if sem_read:
                capabilities.add("semantic_read")
            if sem_query:
                capabilities.add("semantic_query")
            if sem_propose:
                capabilities.add("semantic_propose")
            if sem_govern:
                capabilities.add("semantic_govern")
        documents = None
        if (
            "documents" in capabilities
            and journal is not None
            and getattr(journal, "context_runtime", None) is not None
            and getattr(journal.store, "document_client", None) is not None
            and context.purpose == "chat"
            and (snapshot is None or "search_documents" in snapshot)
        ):
            from compass_agent.documents.service import DocumentTools

            documents = DocumentTools(journal, journal.store.document_client)
        catalog = CatalogContext(
            frozenset(capabilities),
            sandbox=self.tool_loader.sandbox is not None,
            documents=documents,
            semantic_read=sem_read,
            semantic_query=sem_query,
            semantic_propose=sem_propose,
            semantic_govern=sem_govern,
            schedules=schedules,
            schedule_effect=execute_effect if schedules else None,
        )
        declarations = [entry.definition for entry in entries if entry.definition is not None]
        declarations.extend(catalog_definitions(catalog))
        if discovered:
            if schedules or documents:
                self.fit_mcp_tools(declarations, discovered, snapshot)
            else:
                declarations.extend(
                    entry.definition for entry in discovered.entries if entry.definition
                )
        workflow_definitions = catalog_definitions(
            CatalogContext(frozenset({"workflow"}), workflow=True)
        )
        workflow = (
            "workflow" in self.definition.builtin_tools
            and self.workflow_assets is not None
            and (
                CREATE_WORKFLOW in snapshot
                if snapshot is not None
                else has_catalog_room([*declarations, *workflow_definitions])
            )
        )
        if workflow:
            declarations.extend(workflow_definitions)
        validate_catalog(declarations)
        return catalog, declarations, workflow

    async def schedule_capabilities(self, context, journal, snapshot):
        if snapshot is not None:
            return set(snapshot).intersection({"schedule_read", "schedule_write"})
        assert self.schedules is not None
        try:
            await self.schedules.read_access(context)
        except ModelError as error:
            if error.status != 403:
                raise
            return set()
        return {"schedule_read"} if journal.scheduled else {"schedule_read", "schedule_write"}

    @staticmethod
    def fit_mcp_tools(declarations, discovered, snapshot):
        selected = []
        required = discovered.required_tools
        for entry in sorted(discovered.entries, key=lambda item: item.name not in required):
            declaration = entry.definition
            if snapshot is not None and entry.name not in snapshot:
                continue
            if declaration and not has_catalog_room([*declarations, declaration]):
                if entry.name in required:
                    raise ToolRejected("tool_catalog_limit")
                logger.info("analysis.tool_skipped tool=%s reason=catalog_limit", entry.name)
                continue
            selected.append(entry)
            if declaration:
                declarations.append(declaration)
        discovered.entries = tuple(selected)

    async def _select_route(self, command, context, control, budget, question, **options):
        from compass_agent.execution_context import recorded

        return await recorded(
            "routing",
            "routing",
            {
                "question": question,
                "selection": command.selection.model_dump(mode="json"),
                **{
                    key: value.model_dump(mode="json") if isinstance(value, Intent) else value
                    for key, value in options.items()
                },
            },
            lambda: self._select_route_live(command, context, control, budget, question, **options),
            SelectedRoute,
            budget=budget,
        )

    async def _select_route_live(
        self,
        command: AnalysisRunInput,
        context: TrustedContext,
        control: RunControl,
        budget: AutonomyBudget | None,
        question: str,
        *,
        intent_hint: Intent | None,
    ) -> SelectedRoute:
        routing_command = ChatCallInput(
            call_id=uuid5(control.id, "routing"),
            main_model=command.selection,
            input=GenerateInput(messages=[ChatMessage(role="user", content=question)]),
        )
        from compass_agent.execution_context import current_execution

        journal = current_execution.get()
        ctx_rt = getattr(journal, "context_runtime", None) if journal else None
        managed_kwargs = (
            {
                "prompt_generation": int(ctx_rt["generation"]),
                "prompt_engine": journal.store.engine,
                "prompt_reader": journal.prompt_reader,
            }
            if ctx_rt is not None and journal is not None and journal.prompt_reader is not None
            else {}
        )
        try:
            return await self.routing.select_route(
                routing_command,
                context,
                deadline=control.deadline_at,
                check=control.require_running,
                intent_hint=intent_hint,
                **({"attempt_budget": budget} if budget is not None else {}),
                **managed_kwargs,
            )
        except ModelInvocationCanceled as error:
            raise PhaseCanceled(cleanup_confirmed=error.cleanup_confirmed) from None
