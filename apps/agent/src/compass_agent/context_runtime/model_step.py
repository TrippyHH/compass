"""Bridge one logical model call to the existing Journal's prepare, dispatch and replay."""

import asyncio
import hashlib
import json

from sqlalchemy.orm import Session

from compass_agent.context_runtime.contracts import ContextRequest
from compass_agent.context_runtime.pipeline import (
    canonical,
    prepare_input,
    require_tool_bindings,
    sources,
)
from compass_agent.context_runtime.semantics import report_variables
from compass_agent.execution_context import execution_path
from compass_agent.execution_context import finish_local_read as finish_context_read
from compass_agent.llm.contracts import AgentCallResponse
from compass_agent.models.errors import ModelError
from compass_agent.observability.privacy import SKILL_LABELS, tool_label
from compass_agent.schemas import RUN_STREAM_LIMITS, GenerateInput, ModelTokenLimits


def model_limits(route, budget):
    if route.limits and (route.limits.max_input_tokens or route.limits.context_window_tokens):
        return route.limits
    if budget:
        for p in budget.profiles:
            if p.provider_id == route.provider_id and p.binding_version == route.binding_version:
                return ModelTokenLimits(
                    max_input_tokens=p.input_tokens, max_output_tokens=p.output_tokens
                )
    from compass_agent.llm.catalog import catalog_token_limits

    available = catalog_token_limits(route.vendor, route.model)
    if available:
        return available.limits
    raise ModelError("model_budget_unavailable", 503)


def observe(root, receipt, *, restored=False):
    if not root:
        return
    with root.child(
        "context.assemble",
        generation=receipt["generation"],
        restore_mode="restored" if restored else "prepared",
        budget_method=receipt["budget"].get("method"),
        run_id=receipt.get("runId"),
        step_id=hashlib.sha256(receipt["stepKey"].encode()).hexdigest()
        if receipt.get("stepKey")
        else None,
        scope_profile=receipt.get("scopeProfile"),
        classifier=receipt.get("classifier"),
        request_digest=receipt.get("requestDigest"),
        metric_count=len(receipt.get("metrics", ())),
        omitted_count=sum(s["decision"] == "omitted" for s in receipt["selections"]),
        task=receipt["task"],
        stage=receipt["phase"],
        scene_id=receipt["scene"],
        policy_version=receipt["policyVersion"],
        tokens_before=receipt["budget"]["before"],
        tokens_after=receipt["budget"]["after"],
        token_limit=receipt["budget"]["limit"],
    ) as span:
        # Langfuse ingests observation attributes. Keep the complete assembly on
        # its own node, including decisions split across the 16-event OTLP batches.
        used = tuple(
            dict.fromkeys(
                (source.get("assetPath", source["path"]), source["version"])
                for file in receipt["files"]
                for source in file.get("sourceMembers", [file])
            )
        )
        span.native("metadata.prompts_used", tuple(f"{path}@v{version}" for path, version in used))
        span.native("metadata.skills_selected", tuple(dict.fromkeys(receipt["skills"])))
        span.native(
            "metadata.tools_selected", tuple(dict.fromkeys(tool_label(t) for t in receipt["tools"]))
        )
        span.native(
            "metadata.capabilities_excluded",
            tuple(
                dict.fromkeys(
                    f"{name if name in SKILL_LABELS else tool_label(name)}: {reason}"
                    for name, reason in receipt["excluded"]
                )
            ),
        )
        events = []

        def add(name, **fields):
            events.append((name, fields))

        for path, version in used:
            add("prompt.used", prompt_path=path, prompt_version=version)
        for skill in receipt["skills"]:
            add("skill.selected", skill=skill)
        for tool in receipt["tools"]:
            add("tool.selected", tool=tool_label(tool))
        for item in receipt["selections"]:
            add(
                "context.material",
                item_position=item["item"],
                selection=item["decision"],
                reason=item["reason"],
            )
        for _, reason in receipt["excluded"]:
            add("capability.excluded", reason=reason)
        for transform in receipt["compactions"]:
            add(
                "context.compacted",
                reason="budget",
                tokens_before=transform["before"],
                tokens_after=transform["after"],
            )

        # The existing observer retains sixteen events per span. Preserve the full
        # decision list on bounded children of this same assembly operation.
        for name, metadata in events[:16]:
            span.event(name, **metadata)
        for offset in range(16, len(events), 16):
            with span.child("context.decisions") as batch:
                for name, metadata in events[offset : offset + 16]:
                    batch.event(name, **metadata)


def observe_failure(root, binding, phase, error):
    if root:
        with root.child("context.assemble", generation=binding["generation"], stage=phase) as span:
            code = getattr(error, "code", "context_limit")
            span.event("context.rejected", reason=code)
            span.complete("failed", code)


async def call_model(journal, executor, step, draft, route, trusted, control, budget, emit):
    from compass_agent.context_runtime.source_access import check_run_sources, read_capabilities

    path = execution_path.get()
    node_key = f"{path}/model:{step.id}"
    binding = journal.context_binding
    child = "/subagent:" in path
    phase = "analyze" if child else journal.context_phase
    streaming = (
        not child
        and binding.get("answerProtocol") == 3
        and getattr(journal, "tool_phase", None) == "answer_stream"
    )
    scope = trusted.scope
    ctx = ContextRequest(
        str(journal.run_id),
        node_key,
        str(scope.tenant_id),
        str(scope.workspace_id),
        binding["scopeProfile"],
        route.deliverable,
        route.scene_id,
        phase,
        binding["generation"],
        route.binding_version,
    )

    async def read_inputs():
        # Restoring an immutable frame uses its recorded inputs. Current permissions and
        # source access are still checked by revalidate() before using the saved result.
        if await asyncio.to_thread(journal.has_step, node_key):
            return None
        permitted = await journal.capabilities() if journal.capabilities else {}
        issue = binding.get("registryIssue") or getattr(journal, "registry_issue", None)
        registry_context = {"items": [], "resolution": issue} if issue else None
        if not issue and (
            not child
            and (binding.get("registry") or binding.get("glossary"))
            and not draft.continuation_token
            and phase != "identify"
        ):
            from compass_agent.routing.dictionary import semantic_context_args
            from compass_agent.semantic.service import RegistryTools

            service = RegistryTools(journal, trusted)
            question = journal.context_questions.get(path, "")
            initial = getattr(journal, "registry_initial_context", None) if not child else None
            try:
                if binding.get("glossary"):
                    registry_context = await service.api("glossary")
                else:
                    registry_context = dict(
                        initial
                        or await service.api(
                            "context", semantic_context_args(question, route.scene_id)
                        )
                    )
            except ModelError as exc:
                return permitted, {
                    "items": [],
                    "resolution": {"status": "unavailable", "code": exc.code},
                }
            if not child:
                journal.registry_initial_context = registry_context
                registry_context["owner_clarifications"] = [
                    {
                        "mention": choice["args"]["mention"],
                        **(
                            {"definition": choice["customDefinition"]}
                            if choice.get("customDefinition")
                            else {"metric_id": choice["choiceId"]}
                        ),
                    }
                    for choice in getattr(journal, "approved_proposals", ())
                    if choice.get("kind") == "semantic_choice"
                    and (choice.get("choiceId") or choice.get("customDefinition"))
                ]

            from compass_agent.semantic.service import session_results

            if not binding.get("search"):
                registry_context["results"] = await asyncio.to_thread(
                    session_results, journal, trusted
                )
            seen = list(registry_context["items"])
            metric = (registry_context.get("resolution") or {}).get("metric")
            if metric and all(item["version_id"] != metric["version_id"] for item in seen):
                seen.append(metric)
            await asyncio.to_thread(service.record_page, seen)
        return permitted, registry_context

    from time import monotonic

    from compass_agent.context_ops.recorder import record
    from compass_agent.observability.context_spans import active_projection

    started = monotonic()
    projection = {}
    inputs = await finish_context_read(read_inputs())
    previous = journal.context_receipts.get(path)
    memory_block = None
    recall = False
    memory_trace = {}
    modern = binding.get("memoryVersion") == 2
    # 已接受的模型帧沿用私有快照。新工作帧才读取，避免让子任务、路由或续写拿到额外上下文。
    if (
        inputs is not None
        and path == "root"
        and phase != "identify"
        and binding.get("memory")
        and (memory := getattr(journal, "memory_client", None))
    ):
        from compass_agent.context_runtime.memory_provider import (
            MemoryContextProvider,
            analytical,
            should_preload,
        )

        recall = (
            should_preload(journal.memory_response_mode, route.scene_id, route.task_type)
            if modern
            else analytical(journal.user_question)
        )
        # 续写必须保留首次声明的工具前缀，但无需重复加载记忆。
        provider = MemoryContextProvider(memory, journal.store, journal.run_id)
        if modern:
            restored = journal.restored_memory
            if restored:
                if not await finish_context_read(memory.still_visible(restored)):
                    # 撤回后只用原问题重新装配，丢弃旧消息、推理令牌和摘要。
                    from compass_agent.schemas import ChatMessage

                    draft = draft.model_copy(
                        update={
                            "messages": [ChatMessage(role="user", content=journal.user_question)],
                            "continuation_token": None,
                            "thinking": False,
                            "reasoning_effort": None,
                        }
                    )
                    previous = None
                    if optimizer_state := getattr(journal, "optimizer", None):
                        optimizer_state.summary = None
                    memory.history.clear()
                restored.clear()
            preload_info = {"tokens": 0, "skipped": True}
            started = asyncio.get_running_loop().time()
            if recall and not draft.continuation_token:
                memory_block, preload_info = await finish_context_read(
                    provider.load(journal.user_question, day=journal.accepted_at.date().isoformat())
                )
            if not draft.continuation_token:
                preload_info["elapsed"] = round(
                    1000 * (asyncio.get_running_loop().time() - started)
                )
            memory_trace = {"preload": preload_info, "calls": dict(memory.history)}
        elif not draft.continuation_token:
            memory_block = await finish_context_read(provider.load(journal.user_question))
    anchor = None
    if inputs is not None and path == "root" and getattr(journal, "goal_bound", False):
        from compass_agent.goal.anchor import assemble

        anchor = await finish_context_read(asyncio.to_thread(assemble, journal, trusted, budget))
        if draft.continuation_token:
            # 仅按上次宿主回执去掉固定前缀。用户文本即使以 <goal_anchor 开头也必须保留。
            fixed = (previous or {}).get("fixedPrefix", 1)
            draft = draft.model_copy(
                update={
                    "messages": draft.messages[fixed:],
                    "continuation_token": None,
                    "thinking": False,
                    "reasoning_effort": None,
                }
            )
    frame = {}
    fresh = False

    optimizer = getattr(journal, "optimizer", None) if path == "root" else None
    optimized = None

    def build(tx, *, preview_only=False):
        if inputs is None:
            raise ModelError("checkpoint_corrupt", 409)
        permitted, registry_context = inputs
        support = (
            ["support/subagent/analysis.md", "shared/fragments/tool-limit.md"]
            if child
            else ["support/routing/business.md"]
        )
        if optimizer:
            support.append("shared/fragments/context-results.md")
        if route.requires_plan and phase == "plan" and not binding.get("search"):
            support.append("shared/fragments/plan-required.md")
        continuation = None
        if draft.continuation_token:
            if not journal.model_secrets:
                raise ModelError("runtime_state_invalid", 409)
            continuation = journal.model_secrets.open(
                draft.continuation_token, "tool_continuation", ttl=900
            )
        budget_extra = len(canonical(continuation)) if continuation else 0
        schema = None
        if phase == "generate" and not child and binding.get("search"):
            if binding["search"].get("reportFormat") == "comparison_brief":
                from compass_agent.context_runtime.comparison_brief import ComparisonBrief

                schema = ComparisonBrief.model_json_schema()
            else:
                from compass_agent.context_runtime.profiles import search_pack
                from compass_agent.context_runtime.search_verification import search_draft_schema

                progress = getattr(journal, "search_progress", None)
                schema = search_draft_schema(
                    getattr(progress, "previous_draft", None) is not None,
                    pack=search_pack(binding["search"], route.scene_id),
                )
        elif phase == "generate" and not child and route.deliverable != "business_qa":
            from compass_agent.context_runtime.delivery import output_contract

            schema = output_contract(route.deliverable)
        limits = model_limits(route, budget)
        model_draft = draft
        if (
            (binding.get("registry") or binding.get("search"))
            and phase in {"plan", "query", "analyze", "generate"}
            and (route.deliverable != "business_qa" or binding.get("search"))
        ):
            output_limit = limits.max_output_tokens or draft.max_tokens
            profiles = (
                [
                    p.output_tokens
                    for p in budget.profiles
                    if p.provider_id == route.provider_id
                    and p.binding_version == route.binding_version
                ]
                if budget
                else []
            )
            model_draft = draft.model_copy(
                update={"max_tokens": min(8192, output_limit, *profiles)}
            )
        # Root search proposals are published only after verification. Request one
        # JSON response so per-token SSE framing does not consume their wire budget.
        # Recording this choice in the frame also preserves earlier steps on replay.
        if streaming:
            schema = None
            model_draft = model_draft.model_copy(update={"stream": True})
        elif path == "root" and binding.get("search"):
            model_draft = model_draft.model_copy(update={"stream": False})
            # Search opens a fresh phase with verified tool observations. Native
            # reasoning can resume only with the provider's original sealed prefix.
            if not draft.continuation_token and any(m.role == "tool" for m in draft.messages):
                model_draft = model_draft.model_copy(
                    update={"thinking": False, "reasoning_effort": None}
                )
        tool_context = {}
        if binding.get("answerProtocol") == 3:
            tool_context = dict(
                memory_block=memory_block,
                memory_recall=recall,
                memory_active=bool(
                    memory_block
                    or any(
                        event.get("selected") and not event.get("historical")
                        for event in memory_trace.get("calls", {}).values()
                    )
                ),
                answer_mode=getattr(journal, "answer_mode", None),
                selection=getattr(journal, "tool_selection", {}),
                assets=getattr(journal, "tool_assets", {}),
                defaults=getattr(journal, "default_mcp_server_ids", ()),
                skills=getattr(journal, "skill_session", None),
                plugin_pool=getattr(journal, "plugin_pool", None),
                phase="work" if child else getattr(journal, "tool_phase", None) or phase,
                scheduled=getattr(journal, "scheduled", False),
                requires_plan=route.requires_plan,
            )
        value = prepare_input(
            tx,
            ctx,
            binding,
            model_draft,
            limits,
            trusted,
            permitted,
            journal.store.metric_catalog,
            registry_context=registry_context,
            run_facts=None if child else getattr(journal, "prompt_facts", None),
            variables={
                **report_variables(
                    journal.context_questions.get(path, ""),
                    journal.prompt_facts.local_date
                    if getattr(journal, "prompt_facts", None)
                    else journal.context_date,
                    binding["scopeProfile"],
                ),
                "tool_limit": str(RUN_STREAM_LIMITS["toolsPerStep"]),
            },
            as_of=journal.context_date,
            continuation_extra=budget_extra,
            previous=previous,
            output_schema=schema,
            question=journal.context_questions.get(path),
            support_paths=support,
            preview_only=preview_only,
            goal_anchor=anchor,
            child=child,
            optimized=optimized,
            **({"tool_context": tool_context} if tool_context else {}),
        )
        if preview_only:
            assert value.draft is not None
            return value.draft
        projection["checked"] = getattr(value, "checked", None)
        projection["duration"] = int((monotonic() - started) * 1000)
        if optimized:
            from compass_agent.context_runtime.source_access import record_sources_locked
            from compass_agent.runtime.entities import AgentRun

            run = tx.get(AgentRun, journal.run_id)
            record_sources_locked(
                journal.store, tx, run, optimized.receipt["sourceDeps"], journal.epoch
            )
            if not value.request.continuation_token:
                continuation = None
        if memory_trace:
            value.receipt["memoryTrace"] = memory_trace
        data = value.request.model_dump(mode="json", exclude={"continuation_token"})
        return {
            "input": {
                "provider": str(route.provider_id),
                "binding": route.binding_version,
                "request": data,
                "continuationDigest": hashlib.sha256(canonical(continuation)).hexdigest()
                if continuation
                else None,
            },
            "continuation": continuation,
            "memoryEpoch": str(journal.epoch) if memory_trace else None,
            "skillAllowed": sorted(selected_skills.allowed)
            if not child and (selected_skills := tool_context.get("skills"))
            else [],
            "receipt": value.receipt,
        }

    def receive(value, existed):
        nonlocal fresh
        fresh = not existed
        frame.update(value)
        # 每次持租接管都会新建客户端。只采纳已受理帧的真实预加载记录，
        # 避免续写帧的跳过标志或重建时的空对象遮蔽首次供给。
        if trace := value["receipt"].get("memoryTrace"):
            client = getattr(journal, "memory_client", None)
            telemetry = getattr(client, "telemetry", None)
            if telemetry is not None and "preload" in trace:
                meta = trace["preload"]
                if not meta.get("skipped") or "preload" not in telemetry:
                    telemetry["preload"] = meta
        if (
            existed
            and value["receipt"].get("memoryTrace")
            and value.get("memoryEpoch") != str(journal.epoch)
        ):
            journal.restored_memory.append(value["receipt"]["memoryTrace"])
        request_input = value["input"]
        if existed and optimizer and (info := value["receipt"].get("optimization")):
            optimizer.restore(info)
        if (
            value["receipt"]["generation"] != binding["generation"]
            or value["receipt"]["task"] != ctx.task
            or value["receipt"]["phase"] != ctx.phase
            or request_input["provider"] != str(route.provider_id)
            or request_input["binding"] != route.binding_version
        ):
            raise ModelError("workflow_replay_mismatch", 409)
        request = journal.restore_continuation(request_input["request"], value["continuation"])
        if binding.get("answerProtocol") == 3:
            # PostgreSQL JSONB 不保留对象字段顺序。新帧和恢复帧使用相同的规范序列化。
            request = {**request, "tools": json.loads(canonical(request.get("tools", [])))}
        step.prepared_request = GenerateInput.model_validate(request)
        # 重放已提交的模型帧时不会再次进入 prepare_input，必须先复原手选技能和前缀顺序。
        if (
            not child
            and existed
            and value.get("skillAllowed")
            and (skills := getattr(journal, "skill_session", None))
        ):
            skills.freeze(ctx.scene, ctx.task, value["skillAllowed"])
            if value["receipt"].get("toolPhase") == "work":
                skills.order = [t.function.name for t in step.prepared_request.tools]
        if not child and (pool := getattr(journal, "plugin_pool", None)):
            pool.observe(step.prepared_request.tools)

    async def revalidate():
        # 同一轮回放可能缓存了工作阶段的权限。首个可见字符发送前必须再查一次。
        now = (
            await journal.capabilities()
            if streaming and journal.capabilities
            else await read_capabilities(journal)
        )
        receipt = frame["receipt"]
        if binding.get("answerProtocol") == 3 and not now.get("semantic_maintainer"):
            from compass_agent.tools.assembler import GOVERN

            if set(receipt["tools"]).intersection(GOVERN):
                raise ModelError("forbidden", 403)
        if (
            not now.get("analysis")
            or not now.get("model")
            or (
                (
                    receipt["skills"]
                    or any(
                        t == "tool_search" or t.startswith(("mcp_", "workflow_"))
                        for t in receipt["tools"]
                    )
                )
                and not now.get("plugins")
            )
        ):
            raise ModelError("forbidden", 403)
        if (active := receipt.get("skillTrace", {}).get("active")) and not (
            (session := getattr(journal, "skill_session", None))
            and session.still_allowed(now, keys=active)
        ):
            raise ModelError("forbidden", 403)
        # 同一个存活执行 epoch 内因 BoundaryYield 回放已接受步骤时，
        # transient 来源仍属于当前执行连接；若已暂停/崩溃并在新 epoch 恢复，
        # journal.epoch 会轮换为新 UUID，allows() 仍会拒绝旧 epoch 的 transient 引用。
        if streaming:
            # 回答流对用户即时可见，开流前绕过回放缓存，再查一次实时权限和全部材料。
            from compass_agent.context_runtime.source_access import require_run_sources

            await asyncio.to_thread(
                require_run_sources, journal.store, journal.run_id, trusted, epoch=journal.epoch
            )
        elif binding.get("search"):
            from compass_agent.context_runtime.source_access import require_search_sources

            await asyncio.to_thread(require_search_sources, journal, trusted, epoch=journal.epoch)
        else:
            await asyncio.to_thread(check_run_sources, journal, trusted, epoch=journal.epoch)

        def recheck():
            with Session(journal.store.engine) as tx:
                live = getattr(journal, "gateway_bindings", {})
                if live and getattr(journal, "gateway_roles", []) != now.get("actorRoles"):
                    raise ModelError("context_access_changed", 403)
                require_tool_bindings(tx, journal.run_id, trusted, receipt["tools"], live)
                current = sources(tx, trusted.scope)
                if any(current.get(k) != v for k, v in receipt["sources"].items()):
                    raise ModelError("context_access_changed", 403)
                if "database_query" in receipt["tools"] and not current:
                    raise ModelError("context_access_changed", 403)

        await asyncio.to_thread(recheck)
        if receipt.get("metricSources"):
            from compass_agent.context_runtime.source_access import record_source

            for connection, revision in receipt["metricSources"].items():
                await asyncio.to_thread(
                    record_source,
                    journal,
                    {
                        "kind": "metric_dictionary",
                        "tenant": str(trusted.scope.tenant_id),
                        "workspace": str(trusted.scope.workspace_id),
                        "connection": connection,
                        "revision": revision,
                    },
                )

        observe(getattr(executor.models, "root_observation", None), receipt, restored=not fresh)

    async def invoke():
        assert step.prepared_request is not None
        # 只投影新编译的帧。恢复已接受步骤不得复制快照、事件或计费。
        data = None
        if fresh and projection.get("checked"):
            data = record(
                journal.store,
                trusted,
                journal.run_id,
                # 部分调度恢复帧只有步骤 ID，缺少物理调用号时仍须正常推进。
                getattr(step, "model_call_id", None),
                frame["receipt"],
                projection["checked"],
                projection["duration"],
                getattr(executor.models, "root_observation", None),
            )
        token = active_projection.set(data)
        try:
            return await executor._invoke_model_live(
                step,
                step.prepared_request,
                route,
                trusted,
                control,
                budget,
                emit,
                publish_text=streaming,
            )
        finally:
            active_projection.reset(token)

    from compass_agent.harness.context import ContextLimit
    from compass_agent.promptops.errors import PromptError

    try:
        if optimizer and inputs is not None:
            # 短事务只读取装配材料。选择与摘要通过各自的 Journal 调用执行。
            def preview():
                with Session(journal.store.engine) as tx:
                    return build(tx, preview_only=True)

            draft_frame = await finish_context_read(asyncio.to_thread(preview))
            optimized = await optimizer.optimize(
                draft_frame, route, model_limits(route, budget), previous
            )
            from compass_agent.context_runtime.source_access import allows

            if not await asyncio.to_thread(
                allows,
                journal.store,
                trusted,
                optimized.receipt["sourceDeps"],
                epoch=journal.epoch,
                raise_unavailable=True,
            ):
                raise ModelError("source_access_denied", 403)
        result = await journal.call(
            "model",
            node_key,
            {},
            invoke,
            AgentCallResponse,
            budget=budget,
            frame_factory=build,
            receive_frame=receive,
            revalidate=revalidate,
            # A search batch yields after verification, when evidence and remaining
            # budget can be checkpointed together with the executed tool receipts.
            yield_boundary=not binding.get("search"),
        )
    except (ContextLimit, ModelError, PromptError) as error:
        observe_failure(getattr(executor.models, "root_observation", None), binding, phase, error)
        raise
    receipt = frame["receipt"]
    journal.context_receipts[path] = receipt
    if info := receipt.get("optimization"):
        from compass_agent.context_runtime.optimizer import describe

        trace = getattr(emit, "__self__", None)
        identifier = getattr(trace, "steps", {}).get(str(step.id))
        if trace and identifier and (summary := describe(info)):
            trace.update(identifier, summary=summary)
    return result
