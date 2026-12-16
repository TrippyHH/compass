"""Bind task completion, managed Context Runtime 5-phase loop and tools to the Harness."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any
from uuid import uuid5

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
from compass_agent.settings import get_settings
from compass_agent.tools.contracts import (
    ArtifactRef,
    ToolControl,
)

if TYPE_CHECKING:
    from compass_agent.workflows.assets import WorkflowAssets
    from compass_agent.workflows.drafts import WorkflowDrafts


EmitProgress = Callable[[RunProgressEvent], None]


def _split_messages_for_context(
    messages: list[ChatMessage],
) -> tuple[list[ChatMessage], ChatMessage | None, list[ChatMessage]]:
    """将 TaskState 消息序列拆分为历史回合、当前用户问题与本轮已产生工具观察。"""
    non_system = [m for m in messages if m.role != "system"]
    last_user_idx = next(
        (idx for idx in range(len(non_system) - 1, -1, -1) if non_system[idx].role == "user"),
        None,
    )
    if last_user_idx is None:
        return [], None, non_system
    return (
        non_system[:last_user_idx],
        non_system[last_user_idx],
        non_system[last_user_idx + 1 :],
    )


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
        if controlled and journal:
            journal.state_providers[execution_path.get()] = controlled.checkpoint_state
        budget = controlled.budget if controlled else None

        # 受管模式启用五阶段状态机（plan -> query -> analyze -> generate）与动态上下文装配
        managed = bool(
            journal is not None
            and getattr(journal, "context_runtime", None) is not None
            and getattr(journal, "prompt_reader", None) is not None
            and context.scope.kind == "tenant"
        )
        if not managed:
            return await self._execute_legacy_turn(
                state,
                route,
                context,
                control,
                controlled,
                emit,
                budget=budget,
                publish_text=publish_text,
                max_steps=max_steps,
            )

        assert journal is not None and context.scope.kind == "tenant"
        from compass_agent.context_runtime.classifier import task_for_deliverable
        from compass_agent.context_runtime.contracts import ContextRequest
        from compass_agent.context_runtime.delivery import (
            build_deterministic_formal_fallback,
            build_repair_message,
            check_non_additive_guard,
            dashboard_output_schema,
            report_output_schema,
            validate_dashboard_delivery,
            validate_report_delivery,
        )
        from compass_agent.context_runtime.pipeline import prepare_input
        from compass_agent.context_runtime.profiles import parse_scope_profiles

        settings = get_settings()
        scope_profiles = parse_scope_profiles(settings.compass_context_scope_profiles)
        task_type = task_for_deliverable(route.deliverable)  # type: ignore[arg-type]
        journal.context_task = task_type
        journal.context_scene = route.scene_id
        journal.context_deliverable = route.deliverable

        # 若工作区已绑定企业语义 Registry，本轮预先向 Web 拉取实时可见上下文并通过日记确定性缓存
        # （防止 BoundaryYield 或恢复重放重复请求 Web 并改变首包消息前缀摘要）
        sem_registry = getattr(journal, "semantic_registry", None)
        sem_client = getattr(journal.store, "semantic_client", None)
        if sem_registry is not None and sem_client is not None:
            _, cur_q, _ = _split_messages_for_context(state.messages)
            q_text = (cur_q.content or "") if cur_q is not None else ""
            pinned_rids = list(sem_registry.get("releaseIds") or []) or None

            async def _fetch_semantic_context():
                try:
                    if route.tools_enabled:
                        return await sem_client.context(
                            context,
                            question=q_text,
                            pinned_release_ids=pinned_rids,
                        )
                    # 仅启用释义/文档模式时同样读取全部已发布共享术语（TECH_DESIGN §3.3）
                    return await sem_client.glossary(
                        context,
                        pinned_release_ids=pinned_rids,
                    )
                except Exception:
                    # 无法获取语义上下文时保持空缓存，不静默捏造口径
                    return None

            if hasattr(journal, "local_read"):
                journal.semantic_context_cache = await journal.local_read(
                    f"{execution_path.get()}/semantic-context",
                    {
                        "question": q_text,
                        "toolsEnabled": bool(route.tools_enabled),
                        "pinnedReleaseIds": pinned_rids or [],
                    },
                    _fetch_semantic_context,
                )
            else:
                journal.semantic_context_cache = await _fetch_semantic_context()

        # 按路由与工具可用性决定首个执行阶段（identify 已在路由阶段完成）
        available_defs = state.tools.definitions() if state.tools is not None else []
        available_names = {tool.function.name for tool in available_defs}
        if not route.tools_enabled or not available_defs:
            phase: str = "generate"
        elif route.requires_plan and "todo_write" in available_names:
            phase = "plan"
        else:
            phase = "query"

        journal.context_phase = phase
        repair_attempts = 0
        had_tool_observations = False
        # 仅当在完整工具回合边界切换阶段时才清除续接并重写系统帧
        structured_deliverable = route.deliverable in {"dashboard", "business_report"}
        self._managed_builder: Any = None

        def _make_builder(step_phase: str, use_schema: bool):
            def _build(tx):
                defs = state.tools.definitions() if state.tools is not None else []
                tools_map = {t.function.name: t for t in defs}
                history_msgs, current_q, tail_msgs = _split_messages_for_context(state.messages)
                out_format = "text"
                out_schema = None
                if use_schema and route.deliverable == "dashboard":
                    out_format = "schema"
                    out_schema = dashboard_output_schema()
                elif use_schema and route.deliverable == "business_report":
                    out_format = "schema"
                    out_schema = report_output_schema()

                ctx_rt = journal.context_runtime
                assert ctx_rt is not None and context.scope.kind == "tenant"
                ctx_req = ContextRequest(
                    run_id=control.id,
                    step_key=f"phase:{step_phase}",
                    tenant_id=context.scope.tenant_id,
                    workspace_id=context.scope.workspace_id,
                    scope_profile="auto",
                    task=task_type,
                    scene=route.scene_id,
                    phase=step_phase,  # type: ignore[arg-type]
                    generation=int(ctx_rt["generation"]),
                    binding_version=route.binding_version,
                    policy_version=str(ctx_rt.get("policyVersion") or "l21-v2"),
                    policy_digest=str(ctx_rt.get("policyDigest") or ""),
                    deliverable=route.deliverable,  # type: ignore[arg-type]
                )
                # 透传真实模型窗口上限与当前工作空间已授权连接 ID（用于精确预算与指标白名单过滤）
                model_input_limit = 64_000
                context_window = 64_000
                repo = getattr(self.models, "repository", None)
                if repo is not None:
                    try:
                        from compass_agent.llm.catalog import catalog_token_limits
                        from compass_agent.models.entities import Provider

                        prov = tx.get(Provider, route.provider_id)
                        if prov is not None:
                            cat_limits = catalog_token_limits(prov.vendor, prov.api_model)
                            max_in = (
                                cat_limits.limits.max_input_tokens
                                if cat_limits is not None
                                else None
                            )
                            if isinstance(max_in, int) and max_in > 0:
                                model_input_limit = max_in
                                context_window = max_in
                    except Exception:
                        pass

                allowed_bindings: frozenset[str] | None = None
                checker = getattr(journal.store, "source_access", None)
                dc = getattr(checker, "_data_connections", None)
                if dc is not None:
                    try:
                        live_bindings = dc.bindings_for_run(context.scope)
                        allowed_bindings = frozenset(
                            str(b.connection_id or b.workspace_id) for b in live_bindings
                        )
                    except Exception:
                        allowed_bindings = None

                prepared_ctx = prepare_input(
                    tx,
                    journal.prompt_reader,
                    ctx_req,
                    history_messages=history_msgs,
                    current_question=current_q,
                    tail_messages=tail_msgs,
                    available_tools=tools_map,
                    capability_grants=journal.capability_grants,
                    has_database_binding=("database_query" in tools_map),
                    allowed_bindings=allowed_bindings,
                    scope_profiles=scope_profiles,
                    metric_dictionary=getattr(journal.store, "metric_dictionary", None),
                    semantic_context=getattr(journal, "semantic_context_cache", None),
                    run_facts=getattr(journal, "run_facts", None),
                    route_prompt_override=route.route_prompt,
                    requires_plan=route.requires_plan,
                    workflow_enabled=route.workflow_enabled,
                    schedule_tools_enabled=route.schedule_tools_enabled,
                    tools_supported=route.tools_enabled,
                    stream=route.stream and not use_schema,
                    # 结构化交付生成阶段，或阶段切换清空 continuation_token 且已有工具观察时
                    # 关闭深度推理，避免无 reasoning_content 续接令牌触发 continuation_invalid 拒绝
                    thinking=(
                        route.thinking
                        and not use_schema
                        and not (
                            state.continuation_token is None
                            and any(m.role == "tool" for m in tail_msgs)
                        )
                    ),
                    controlled=controlled is not None,
                    deepseek=route.deepseek,
                    continuation_token=state.continuation_token,
                    output_format=out_format,
                    output_schema=out_schema,
                    model_input_limit=model_input_limit,
                    context_window=context_window,
                )
                # 将本轮模型首包注入的共享术语与匹配资产凭据并入 Run 来源血缘，供恢复与交付复核
                for sref in prepared_ctx.receipt.get("semanticSourceRefs") or ():
                    if isinstance(sref, dict) and sref not in journal.accepted_source_refs:
                        journal.accepted_source_refs.append(sref)
                return prepared_ctx

            return _build

        def prepare():
            journal.context_phase = phase
            use_schema = phase == "generate" and structured_deliverable
            self._managed_builder = _make_builder(phase, use_schema)
            # 占位请求仅用于外层循环类型签名；真实请求由 Journal 事务内 frame_factory 装配密封
            placeholder = generate_input(
                self.definition,
                state.messages,
                state.continuation_token,
                route,
                controlled=controlled is not None,
            )
            if state.tools is not None:
                placeholder = placeholder.model_copy(update={"tools": state.tools.definitions()})
            return placeholder, (phase, use_schema)

        async def handle(step, result, prepared):
            nonlocal phase, repair_attempts, had_tool_observations
            step_phase, use_schema = prepared[1]
            calls = tuple(result.tool_calls)
            if state.trace:
                state.trace.bind_calls(str(step.id), calls, ())
            if not calls:
                control.require_running()
                # 1. plan 阶段文本完成 -> 在无未决工具边界平滑切换至 query
                if step_phase == "plan" and route.tools_enabled:
                    state.messages.append(ChatMessage(role="assistant", content=result.text))
                    state.continuation_token = None
                    phase = "query"
                    return RepeatStep()

                # 2. 结构化交付（看板/经营报告）在 query/analyze 获取完事实后进入 generate 阶段
                if step_phase in {"query", "analyze"} and structured_deliverable:
                    if result.text.strip():
                        state.messages.append(ChatMessage(role="assistant", content=result.text))
                    state.continuation_token = None
                    phase = "generate"
                    return RepeatStep()

                # 3. generate 阶段执行结构化交付宿主校验与至多一次有界修正
                if step_phase == "generate" and use_schema:
                    validator = (
                        validate_dashboard_delivery
                        if route.deliverable == "dashboard"
                        else validate_report_delivery
                    )
                    verdict = validator(
                        result.text,
                        accepted_fact_ids=frozenset(journal.accepted_fact_refs),
                    )
                    # 对正式指标结果增加不可加性护栏（禁止比率与期末库存快照被直接加总）
                    if verdict.ok and journal.formal_receipts:
                        add_errors = check_non_additive_guard(result.text, journal.formal_receipts)
                        if add_errors:
                            from compass_agent.context_runtime.delivery import (
                                DeliveryValidationResult,
                            )

                            verdict = DeliveryValidationResult(ok=False, errors=add_errors)
                    if verdict.ok:
                        for cand in verdict.artifacts:
                            art_id = str(uuid5(control.id, f"delivery:{step.id}:{cand.slot}"))
                            ref = ArtifactRef(
                                id=art_id,
                                name=cand.filename,
                                media_type=cand.media_type,
                                run_id=control.id,
                                step_id=step.id,
                                tool_call_id=f"delivery:{cand.slot}",
                                byte_size=len(cand.content),
                                sha256=cand.sha256,
                            )
                            journal.pending_delivery_artifacts.append(
                                (
                                    ref,
                                    cand.content,
                                    {
                                        "origin": "model_delivery",
                                        "documentKind": cand.document_kind,
                                        "sourceRefs": list(journal.accepted_source_refs),
                                        "factRefs": list(cand.fact_refs),
                                        "attemptId": journal.last_attempt,
                                    },
                                )
                            )
                        return RunCompleted(
                            status="completed",
                            finalAnswer=self._final_answer(verdict.answer_text),
                            file=AnalysisFileNone(status="none"),
                        )

                    # 校验失败且尚有修正额度：从固定代次读取 repair.md 触发唯一一次修正
                    if repair_attempts < 1:
                        from sqlalchemy.orm import Session

                        repair_attempts += 1
                        with Session(journal.store.engine) as tx:
                            (repair_prompt,) = journal.prompt_reader.load_exact(
                                tx,
                                int(journal.context_runtime["generation"]),
                                ("support/delivery/repair.md",),
                            )
                        state.messages.append(ChatMessage(role="assistant", content=result.text))
                        state.messages.append(
                            ChatMessage(
                                role="user",
                                content=build_repair_message(
                                    repair_prompt.body,
                                    verdict.errors,
                                    accepted_fact_ids=sorted(journal.accepted_fact_refs),
                                ),
                            )
                        )
                        state.continuation_token = None
                        return RepeatStep()

                    # 单次修正后仍未通过：若本轮已有当前可用的正式指标回执，
                    # 确定性导出原行与列（Markdown + CSV）
                    formal_fallback = build_deterministic_formal_fallback(
                        deliverable=route.deliverable,
                        formal_receipts=journal.formal_receipts,
                        errors=verdict.errors,
                    )
                    if formal_fallback is not None:
                        for cand in formal_fallback.artifacts:
                            art_id = str(uuid5(control.id, f"delivery:{step.id}:{cand.slot}"))
                            ref = ArtifactRef(
                                id=art_id,
                                name=cand.filename,
                                media_type=cand.media_type,
                                run_id=control.id,
                                step_id=step.id,
                                tool_call_id=f"delivery:{cand.slot}",
                                byte_size=len(cand.content),
                                sha256=cand.sha256,
                            )
                            journal.pending_delivery_artifacts.append(
                                (
                                    ref,
                                    cand.content,
                                    {
                                        "origin": "model_delivery",
                                        "documentKind": cand.document_kind,
                                        "sourceRefs": list(journal.accepted_source_refs),
                                        "factRefs": list(cand.fact_refs),
                                        "attemptId": journal.last_attempt,
                                    },
                                )
                            )
                        return RunCompleted(
                            status="completed",
                            finalAnswer=self._final_answer(formal_fallback.answer_text),
                            file=AnalysisFileNone(status="none"),
                        )
                    safe_fallback = (
                        "本次结构化交付未通过宿主完整性校验，已保留安全摘要供复核与重试：\n\n"
                        + "；".join(verdict.errors)
                    )
                    return RunCompleted(
                        status="completed",
                        finalAnswer=self._final_answer(safe_fallback),
                        file=AnalysisFileNone(status="none"),
                    )

                return RunCompleted(
                    status="completed",
                    finalAnswer=self._final_answer(result.text),
                    file=AnalysisFileNone(status="none"),
                )

            if len(calls) > RUN_STREAM_LIMITS["toolsPerStep"]:
                raise RunFailure("model_incomplete")
            if not controlled and max_steps is not None and step.index >= max_steps:
                raise RunFailure("step_limit")
            had_tool_observations = True
            return None

        async def dispatch(step, request):
            nonlocal phase
            if state.tools is None:
                raise RunFailure("internal_error")
            # 使用本步实际装配后的工具子集作为 visible_names；空集 [] 必须严格拦截，不得回退全量工具
            active_tools = request.tools
            if (
                journal.last_context_receipt
                and journal.last_context_receipt.get("toolsSelected") is not None
            ):
                allowed = set(journal.last_context_receipt["toolsSelected"])
                active_tools = [t for t in request.tools if t.function.name in allowed]
            outcome = await state.tools.dispatch(step, active_tools)
            # 数据分析任务在完成工具取数回合边界后推进至 analyze 阶段（同时清除续接重写系统帧）
            if phase == "query" and task_type == "data_analysis" and had_tool_observations:
                phase = "analyze"
                state.continuation_token = None
            return outcome

        try:
            # 受管结构化交付关闭中间未校验原始流推送，避免把 JSON 草稿直接流到对话框
            stream_text = publish_text and not structured_deliverable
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
                publish_text=stream_text,
            )
        finally:
            self._managed_builder = None

    async def _invoke_model(
        self, step, request, route, context, control, budget, emit=None, *, publish_text=True
    ):
        """受管主模型调用统一走 context_runtime.model_step.call_model；旧 Run 沿原路径。"""
        from compass_agent.execution_context import current_execution, execution_path

        journal = current_execution.get()
        builder = getattr(self, "_managed_builder", None)
        if (
            builder is not None
            and journal is not None
            and getattr(journal, "context_runtime", None) is not None
            and execution_path.get() == "root"
        ):
            from compass_agent.context_runtime.model_step import call_model

            response, _receipt = await call_model(
                journal,
                step_key=f"root/model:{step.id}",
                provider_id=str(route.provider_id),
                binding_version=route.binding_version,
                continuation_token=request.continuation_token,
                build=builder,
                dispatch=lambda assembled_req, _rcpt: self._invoke_model_live(
                    step,
                    assembled_req,
                    route,
                    context,
                    control,
                    budget,
                    emit,
                    publish_text=publish_text,
                ),
                budget=budget,
                observation=getattr(self.models, "root_observation", None),
            )
            return response

        return await super()._invoke_model(
            step,
            request,
            route,
            context,
            control,
            budget,
            emit,
            publish_text=publish_text,
        )

    async def _execute_legacy_turn(
        self,
        state: TaskState,
        route: RunRoute,
        context: TrustedContext,
        control: ToolControl,
        controlled: RuntimeSession | None,
        emit: EmitProgress,
        *,
        budget: Any,
        publish_text: bool,
        max_steps: int | None,
    ) -> RunResult:
        """历史未绑定 contextRuntime 的 Run 与独立单测继续走既有兼容路径。"""

        def prepare():
            request = generate_input(
                self.definition,
                state.messages,
                state.continuation_token,
                route,
                controlled=controlled is not None,
            )
            if state.tools is not None:
                request = request.model_copy(update={"tools": state.tools.definitions()})
            return request, None

        async def handle(step, result, prepared):
            calls = tuple(result.tool_calls)
            if state.trace:
                state.trace.bind_calls(str(step.id), calls, ())
            if not calls:
                control.require_running()
                return RunCompleted(
                    status="completed",
                    finalAnswer=self._final_answer(result.text),
                    file=AnalysisFileNone(status="none"),
                )
            if len(calls) > RUN_STREAM_LIMITS["toolsPerStep"]:
                raise RunFailure("model_incomplete")
            if not controlled and max_steps is not None and step.index >= max_steps:
                raise RunFailure("step_limit")
            return None

        async def dispatch(step, request):
            if state.tools is None:
                raise RunFailure("internal_error")
            return await state.tools.dispatch(step, request.tools)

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
        )
