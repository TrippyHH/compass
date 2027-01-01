"""Compose generic model routing, authorized tools and durable Run execution."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from traceback import extract_tb
from uuid import uuid5

from sqlalchemy.exc import DBAPIError

from compass_agent.harness.autonomy import (
    AutonomyBudget,
    AutonomyLimits,
    AutonomyStopped,
)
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
from compass_agent.prompt_assets import prompt_text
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


def route_supports_tools(selected, journal):
    if getattr(journal, "context_binding", None) and selected.deliverable in {
        "existing",
        "clarify",
    }:
        if selected.features.response_mode == "clarify":
            return False
    return selected.provider.capabilities.tools.state == "supported"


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
        from compass_agent.context_runtime.run_facts import prompt_environment

        with prompt_environment(context):
            return await self._run(command, context, control, emit, verifiers=verifiers)

    async def _run(self, command, context, control, emit, *, verifiers):
        trace = ExecutionTrace(emit)
        emit = trace.emit
        state: TaskState | None = None
        discovered = None
        limits = self.autonomy_limits
        if command.constraints and command.constraints.max_steps is not None:
            limits = replace(limits, steps=min(limits.steps, command.constraints.max_steps))
        from compass_agent.execution_context import current_execution

        journal = current_execution.get()
        search = (getattr(journal, "context_binding", None) or {}).get("search")
        if search and search.get("maxToolCalls") is not None:
            limits = replace(limits, tools=min(limits.tools, search["maxToolCalls"]))
        controlled = (
            RuntimeSession(self.autonomy_profiles, limits)
            if self.autonomy_profiles is not None
            else None
        )
        stop_reason: str | None = None
        candidate: RunResult = RunFailed(status="failed", errorCode="internal_error")
        stage = "tool_setup"
        try:
            if search and not self.autonomy_profiles:
                raise AutonomyStopped("model_budget_unavailable")
            # Retained user assets are readable, but retired execution contracts are unavailable.
            if command.workflow_asset_ref is not None:
                raise RunFailure("workflow_unavailable")
            self._prepare_selection(journal, command)
            discovered = await self._discover_tools(context, control, journal)
            provider = self.tools_provider
            provided = (
                await control.perform(lambda: provider(context, control, emit)) if provider else ()
            )
            entries = (*self.definition.tools, *provided)
            snapshot = (
                await control.perform(lambda: asyncio.to_thread(journal.catalog_declarations))
                if journal and hasattr(journal, "catalog_declarations")
                else None
            )
            catalog, declarations, workflow = await self.tool_catalog(
                context, journal, entries, discovered, snapshot
            )
            budget = controlled.budget if controlled else None
            stage = "routing"
            await self._select_history(journal, context, control, budget, command.question)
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
            route, supported = self._model_route(selected, journal, command, search, declarations)
            if journal:
                journal.memory_response_mode = selected.features.response_mode
            state = TaskState(
                initial_messages(self.definition, command, route, workflow=workflow and supported)
            )
            if "schedule_read" in catalog.enabled:
                guidance = prompt_text(
                    "shared/tools/schedule-guidance.md"
                    if supported
                    else "shared/tools/schedule-unavailable.md"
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
            bindings.snapshot = snapshot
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
            if isinstance(candidate, RunCompleted) and getattr(journal, "memory_client", None):
                # 这里只保留验证后的引用。解析工具回执、构造候选和读取开关均在发布后进行。
                journal.memory_inputs = (selected, route, state)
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
            _failure_diagnostic(
                emit,
                control,
                stage,
                error,
                (error.reason_code or error.code)
                if error.code == "source_access_denied"
                else error.code,
            )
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
            if search and state and state.tools and state.tools.search_dispatch:
                # A canceled physical request can outlive its logical receipt. Its
                # durable reservation still contributes to the terminal accounting.
                controlled.budget.tools = await asyncio.to_thread(
                    state.tools.search_dispatch.reserved_count
                )
            emit(controlled.result_event(result, stop_reason))
        return result

    @staticmethod
    def _model_route(selected, journal, command, search, declarations):
        capabilities = selected.provider.capabilities
        supported = route_supports_tools(selected, journal)
        deliverable = getattr(selected, "deliverable", None)
        if (getattr(journal, "context_binding", None) or {}).get("answerProtocol") == 3:
            from compass_agent.tools.assembler import DIRECT

            # 路由把寒暄、澄清和拒答标为 existing。沿用问答上下文让它们也走流前复权，
            # 同时禁止声明工具，以免回退到旧的非托管模型调用。
            if getattr(journal, "tool_selection", {}).get("skillIds"):
                supported = capabilities.tools.state == "supported"
                if deliverable in {"existing", "clarify"}:
                    deliverable = "business_qa"
            elif selected.intent.scene_id in DIRECT:
                supported = False
                deliverable = "business_qa"
            elif not supported and deliverable in {"existing", "clarify"}:
                deliverable = "business_qa"
        route = RunRoute(
            provider_id=selected.provider.id,
            binding_version=selected.provider.binding_version,
            model_label=selected.provider.alias,
            scene_id=selected.intent.scene_id,
            task_type=selected.features.task_type,
            route_prompt=selected.prompt,
            stream=capabilities.stream.state == "supported",
            thinking=capabilities.thinking.state == "supported",
            deepseek=selected.provider.vendor == "deepseek"
            and (journal is None or getattr(journal, "deepseek_thinking", False)),
            tools_enabled=supported and bool(declarations),
            deliverable=deliverable,
            limits=selected.provider.generation_profile.effective_limits
            if getattr(selected.provider, "generation_profile", None)
            else None,
            requires_plan=bool(command.constraints and command.constraints.plan == "required")
            or (bool(search) and selected.features.task_type == "复合任务"),
            vendor=selected.provider.vendor,
            model=selected.provider.api_model,
        )
        return route, supported

    @staticmethod
    def _prepare_selection(journal, command):
        binding = getattr(journal, "context_binding", None) or {}
        if binding.get("answerProtocol") == 3:
            selection = command.constraints.tool_selection if command.constraints else None
            journal.tool_selection = (
                selection.model_dump(mode="json", by_alias=True) if selection else {}
            )
            journal.model_selection = command.selection.model_dump(mode="json", by_alias=True)

    async def _discover_tools(self, context, control, journal):
        grants = {}
        binding = getattr(journal, "context_binding", None)
        if binding:
            grants = await journal.capabilities() if journal.capabilities else {}
            if not grants.get("analysis") or not grants.get("model"):
                raise ModelError("forbidden", 403)
            from compass_agent.context_runtime.profiles import discover_plugins

            if grants.get("plugins") is not True or not discover_plugins(
                binding["scopeProfile"], bool(binding.get("registry"))
            ):
                return None
        if binding and binding.get("answerProtocol") == 3:
            selected = set(journal.tool_selection.get("mcpServerIds", []))
            from compass_agent.settings import get_settings
            from compass_agent.tools.mcp.repository import owner_key

            gateway = bool(
                not selected and get_settings().mcp_gateway_url and grants.get("actorRoles")
            )
            if journal.scheduled and not gateway:
                return None

            # 默认集合只影响工具发现，不能冒充显式选择而阻断闲聊直出。
            repo = getattr(self.tool_loader, "repository", None)
            if callable(repo):
                repo = repo()
            modes = (
                await asyncio.to_thread(load_modes, owner_key(context))
                if not journal.scheduled
                and (load_modes := getattr(repo, "load_enabled_modes", None))
                else {}
            )
            journal.mcp_loading_modes = modes
            journal.default_mcp_server_ids = set(modes) if not selected else set()
            selected = selected or journal.default_mcp_server_ids
            if not selected and not gateway:
                return None
            run = await control.perform(
                lambda: self.tool_loader.discover(
                    context, control, defer_catalog_limit=True, selected_connections=selected
                )
            )
            if gateway and run:
                from compass_agent.tools.mcp.gateway_bridge import attach

                try:
                    await control.perform(
                        lambda: attach(run, context, journal, grants["actorRoles"])
                    )
                except BaseException:
                    await run.close()
                    raise
            return run
        options = (
            {"defer_catalog_limit": True}
            if self.schedules and journal and journal.schedule_tools
            else {}
        )
        return await control.perform(lambda: self.tool_loader.discover(context, control, **options))

    async def tool_catalog(self, context, journal, entries, discovered, snapshot):
        capabilities = self.definition.builtin_tools
        schedules = self.schedules if journal and journal.schedule_tools else None
        if schedules:
            capabilities |= await self.schedule_capabilities(context, journal, snapshot)
        semantic = None
        if journal and (getattr(journal, "context_binding", None) or {}).get("registry"):
            from compass_agent.semantic.service import RegistryTools

            semantic = RegistryTools(journal, context)
            try:
                grants = (await semantic.api("manifest"))["capabilities"]
            except ModelError as exc:
                journal.registry_issue = {"status": "unavailable", "code": exc.code}
                grants = {}
            capabilities = capabilities | {f"semantic_{k}" for k, v in grants.items() if v}
        documents = None
        if search := getattr(journal, "search_snapshot", None):
            if set(search["kinds"]) & {"knowledge", "history", "external"}:
                from compass_agent.documents.service import DocumentTools

                documents = DocumentTools(journal, context)
                capabilities = capabilities | {"documents"}
        # 恢复旧 Run 时沿用已冻结工具集和提示词代次，避免追加未发布的声明。
        from compass_agent.context_runtime.pipeline import L26_DIGEST, L28_DIGEST
        from compass_agent.context_runtime.profiles import POLICY_DIGEST

        binding = getattr(journal, "context_binding", None) or {}
        if binding.get("answerProtocol") == 3:
            capabilities = capabilities | {"final_answer"}
            if getattr(journal, "scheduled", False):
                capabilities = capabilities - {
                    "schedule_write",
                    "semantic_draft",
                    "semantic_govern",
                    "goal",
                }
        if (
            context.purpose == "chat"
            and "database" in capabilities
            and binding.get("policyDigest")
            in (
                POLICY_DIGEST,
                L26_DIGEST,
                L28_DIGEST,
                "d4fc72d6cf4f4a0d400c56ee299f05401875b2cc55b1b4237ad1c59e56d0b2ef",
            )
            and (snapshot is None or "read_tool_result" in snapshot)
        ):
            capabilities = capabilities | {"read_tool_result"}
        if (
            journal
            and self.autonomy_profiles is not None
            and context.purpose == "chat"
            and not getattr(journal, "scheduled", False)
            and getattr(getattr(journal, "store", None), "scheduler", None)
            and binding.get("answerProtocol") in (2, 3)
            and not search
            and (snapshot is None or "goal" in snapshot)
        ):
            capabilities = capabilities | {"goal"}
        catalog = CatalogContext(
            frozenset(capabilities),
            documents=documents,
            semantics=semantic,
            sandbox=self.tool_loader.sandbox is not None,
            schedules=schedules,
            schedule_effect=execute_effect if schedules else None,
        )
        declarations = [entry.definition for entry in entries if entry.definition is not None]
        declarations.extend(catalog_definitions(catalog))
        if (
            binding.get("answerProtocol") == 3
            and hasattr(journal, "store")
            and (snapshot is None or "load_skill" in snapshot)
        ):
            from compass_agent.context_runtime.source_access import read_capabilities
            from compass_agent.skills.runtime import open_session
            from compass_agent.tools.catalog import skill_registration

            journal.skill_session = await asyncio.to_thread(
                open_session, journal, context, await read_capabilities(journal)
            )
            if journal.skill_session.packages:
                declarations.append(skill_registration(journal.skill_session).definition)
                if self.tool_loader.sandbox and any(
                    p.signatures for p in journal.skill_session.packages.values()
                ):
                    from compass_agent.tools.catalog import script_registration

                    declarations.append(
                        script_registration(
                            journal.skill_session, self.tool_loader.sandbox
                        ).definition
                    )
        if (binding.get("memory") or binding.get("memoryGoal")) and not getattr(
            journal, "scheduled", False
        ):
            from compass_agent.memory.client import MemoryClientScope, MemoryServiceClient
            from compass_agent.tools.catalog import MEMORY_TOOLS

            settings = journal.store.source_settings
            from compass_agent.documents.embeddings import embed

            async def embedding(text):
                return (await embed(journal.store.engine, settings, [text]))[0]

            version = binding.get("memoryVersion", 1)
            journal.memory_client = MemoryServiceClient(
                MemoryClientScope.from_context(context),
                settings.memory_api_url,
                settings.memory_internal_token,
                version=version,
                embed=embedding if version == 2 else None,
                query_timeout=settings.compass_memory_embed_search_timeout_ms / 1000,
            )
            journal.memory_tools = [
                register(journal.memory_client, journal.user_question)
                for name, register in MEMORY_TOOLS.items()
                if binding.get("memory")
                and (snapshot is None or name in snapshot)
                and (version == 2 or name != "memory_get")
            ]
            declarations.extend(t.definition for t in journal.memory_tools)
        if discovered:
            if binding.get("answerProtocol") == 3:
                from compass_agent.settings import get_settings
                from compass_agent.tools.builtin.tool_search import registration
                from compass_agent.tools.tool_search_engine import SearchPool

                servers = {key: s.config.name for key, s in discovered.sessions.items()}
                modes = getattr(journal, "mcp_loading_modes", {})
                # 预留检索入口，截断后重建索引，确保所有命中都确实可调度。
                pool = SearchPool(discovered.entries, servers, modes, get_settings())
                if pool.items:
                    declarations.append(registration(pool).definition)
                original_count = len(discovered.entries)
                self.fit_mcp_tools(declarations, discovered, snapshot)
                journal.plugin_pool = (
                    pool
                    if len(discovered.entries) == original_count
                    else SearchPool(discovered.entries, servers, modes, get_settings())
                )
            elif schedules or "read_tool_result" in capabilities:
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

    async def _select_history(self, journal, context, control, budget, question):
        if getattr(journal, "history_groups", None) is not None:
            from compass_agent.context_runtime.optimizer import Optimizer

            journal.optimizer = Optimizer(journal, self, context, control, budget, question)
            await control.perform(journal.optimizer.before_route)

    async def _select_route(self, command, context, control, budget, question, **options):
        from compass_agent.execution_context import current_execution, recorded

        journal = current_execution.get()
        if getattr(journal, "context_binding", None):
            from compass_agent.context_runtime.source_access import require_run_sources

            await asyncio.to_thread(
                require_run_sources, journal.store, journal.run_id, context, epoch=journal.epoch
            )
        return await recorded(
            "routing_host"
            if getattr(journal, "context_binding", None)
            and isinstance(self.routing, RoutingService)
            else "routing",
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
        from compass_agent.execution_context import current_execution

        messages = []
        binding = getattr(current_execution.get(), "context_binding", None) or {}
        opt = getattr(current_execution.get(), "optimizer", None)
        if opt:
            from compass_agent.context_runtime.classifier import classification_history

            messages = classification_history(opt.selection.retained, question)
            if messages:
                from compass_agent.context_runtime.history import dependencies
                from compass_agent.context_runtime.source_access import record_sources

                # 只登记实际交给分类器的尾部问答，供分类器发送和恢复时复核权限。
                classified = opt.selection.retained[-(len(messages) // 2) :]
                if refs := dependencies(classified):
                    await asyncio.to_thread(record_sources, current_execution.get(), refs)
        elif binding and not binding.get("search"):
            for pair in command.history:
                messages.extend(
                    (
                        ChatMessage(role="user", content=pair.question),
                        ChatMessage(role="assistant", content=pair.answer),
                    )
                )
        routing_command = ChatCallInput(
            call_id=uuid5(control.id, "routing"),
            main_model=command.selection,
            input=GenerateInput(messages=[*messages, ChatMessage(role="user", content=question)]),
        )
        try:
            return await self.routing.select_route(
                routing_command,
                context,
                deadline=control.deadline_at,
                check=control.require_running,
                intent_hint=intent_hint,
                **({"attempt_budget": budget} if budget is not None else {}),
            )
        except ModelInvocationCanceled as error:
            raise PhaseCanceled(cleanup_confirmed=error.cleanup_confirmed) from None
