"""Compile one bound, authorized logical model request and a private decision receipt."""

import hashlib
import json
from dataclasses import asdict
from datetime import date
from typing import TYPE_CHECKING

from sqlalchemy import select

from compass_agent.context_runtime.contracts import (
    AccessRef,
    Compaction,
    ContextItem,
    ContextRequest,
    PreparedContext,
    Selection,
    SourceRef,
)
from compass_agent.context_runtime.profiles import (
    POLICY_DIGEST,
    POLICY_VERSION,
    resolve_profile,
    scope_profile,
)
from compass_agent.data_connections.entities import DataConnection
from compass_agent.harness.context import ContextLimit
from compass_agent.models.errors import ModelError
from compass_agent.schemas import RUN_CONTEXT_MESSAGES, ChatMessage

if TYPE_CHECKING:
    from compass_agent.schemas import ModelTokenLimits


# The file provider's selection rules and tool gates are preserved when registry is disabled.
FILE_POLICY_DIGEST = "afc5fd0aeb8ad8f2217e759ec216091243ace17d08c0506fef942095469b6699"


L28_DIGEST = "d1bfde8443571b32b5a1259ce8d32dce7e0b250dc48258fb8e018e7480049db1"
L26_DIGEST = "e408b9bfc242e432bda6aa2f141301bda7a65076241678e37913ea8632b9321a"


def compatible_policy(version, digest, *, registry=False):
    from compass_agent.promptops.layout import LEGACY_POLICY_DIGESTS

    return version == POLICY_VERSION and (
        digest in (POLICY_DIGEST, L28_DIGEST, L26_DIGEST)
        or digest == "d4fc72d6cf4f4a0d400c56ee299f05401875b2cc55b1b4237ad1c59e56d0b2ef"
        # 兼容第 23 课已发布的快照，工具目录会按原代次关闭新能力。
        or digest == "e2b8669717764d1869ba10ae568d713b771d965685b3751580e3a0c26f471b67"
        or digest in LEGACY_POLICY_DIGESTS
        or (not registry and digest == FILE_POLICY_DIGEST)
    )


def pin(tx, context, store):
    from compass_agent.promptops.reader import PromptReader

    generation = PromptReader.pin_current(tx)
    info = PromptReader.describe(tx, generation)
    from compass_agent.semantic.client import enabled

    if not compatible_policy(
        info.policy_version,
        info.policy_digest,
        registry=enabled(store.source_settings, context.scope.workspace_id)
        if hasattr(store, "source_settings")
        else False,
    ):
        raise ModelError("context_policy_unavailable", 503)
    return {
        "schemaVersion": 1,
        "generation": generation,
        "answerProtocol": 3
        if info.policy_digest in (POLICY_DIGEST, L28_DIGEST)
        else 2
        if info.policy_digest == L26_DIGEST
        else 1,
        "policyVersion": POLICY_VERSION,
        "policyDigest": info.policy_digest,
        "manifestDigest": info.manifest_digest,
        "dictionaryDigest": store.metric_catalog.active,
        "scopeProfile": scope_profile(context.scope, store.context_scopes),
        "scopeConfigDigest": hashlib.sha256(
            canonical(
                sorted(
                    (str(r.tenant_id), str(r.workspace_id or ""), r.profile)
                    for r in store.context_scopes
                )
            )
        ).hexdigest(),
    }


def exact(tx, binding, paths):
    from compass_agent.promptops.reader import PromptReader

    if not compatible_policy(
        binding["policyVersion"], binding["policyDigest"], registry=bool(binding.get("registry"))
    ):
        raise ModelError("context_policy_unavailable", 503)
    info = PromptReader.describe(tx, binding["generation"])
    if (info.policy_version, info.policy_digest) != (
        binding["policyVersion"],
        binding["policyDigest"],
    ) or (binding.get("manifestDigest") and info.manifest_digest != binding["manifestDigest"]):
        raise ModelError("context_policy_unavailable", 503)
    return PromptReader.load_exact(tx, binding["generation"], tuple(dict.fromkeys(paths)))


def sources(tx, scope):
    return {
        str(key): revision
        for key, revision in tx.execute(
            select(DataConnection.id, DataConnection.revision).where(
                DataConnection.tenant_id == scope.tenant_id,
                DataConnection.workspace_id == scope.workspace_id,
            )
        )
    }


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def input_budget(limits: "ModelTokenLimits", output: int):
    candidates = [
        limit
        for limit in (
            limits.max_input_tokens,
            limits.context_window_tokens - output if limits.context_window_tokens else None,
        )
        if limit is not None
    ]
    if not candidates:
        raise ModelError("model_budget_unavailable", 503)
    return min(candidates) - 32


def collect(messages, required_positions=(), metric_access=(), organization_position=None):
    """Keep complete conversational turns and assistant/tool result batches together."""
    items = []
    group = 0
    last_user = max((i for i, m in enumerate(messages) if m.role == "user"), default=0)
    for i, m in enumerate(messages):
        if m.role == "user":
            group += 1
        required = i >= last_user or m.role == "system" or i in required_positions
        kind = (
            "instruction"
            if m.role == "system"
            else "tool"
            if m.role == "tool" or m.tool_calls
            else "conversation"
        )
        trust = "managed" if m.role == "system" else "observation" if kind == "tool" else "actor"
        if i == organization_position:
            required, kind, trust = True, "organization", "observation"
        elif i in required_positions:
            kind, trust = "metric", "dictionary"
        payload = canonical(m.model_dump(mode="json", exclude_none=True))
        items.append(
            ContextItem(
                str(i),
                kind,
                m,
                SourceRef(kind, hashlib.sha256(payload).hexdigest(), "1"),
                str(group),
                required,
                access=metric_access if kind == "metric" else (),
                trust=trust,
                byte_bound=len(payload) + 8,
            )
        )
    return items


def check_excluded(checked, optimized, scope):
    from dataclasses import replace

    from compass_agent.context_runtime.history import dependencies
    from compass_agent.context_security.guard import ContextSecurityGuard

    # 对未入窗的材料独立执行同样的保护，关联它们的来源只作用于快照。
    hidden = []
    reasons = []
    dropped = set(optimized.receipt["selection"]["dropped"])
    # 同一轮关掉的多个工具批次 ordinal 都是 0，不能把它们合并成同一个回放单元。
    for group_no, group in enumerate(optimized.excluded_groups):
        for candidate in collect(group.messages):
            hidden.append(
                replace(
                    candidate,
                    item_id=str(len(checked.items) + len(hidden)),
                    required=False,
                    group="history-" + str(group_no),
                    trust="actor" if candidate.message.role == "user" else "observation",
                )
            )
            reasons.append("selection" if group.id in dropped else "compaction")
    extra = ContextSecurityGuard().enforce(hidden, scope)
    return replace(
        checked,
        events=checked.events + extra.events,
        blocked=checked.blocked | extra.blocked,
        excluded=tuple(zip(extra.items, reasons, strict=True)),
        dependencies=tuple(dependencies(optimized.excluded_groups)),
    )


FRAME_BYTE_LIMIT = 192 * 1024


def fit(
    value,
    limit,
    *,
    continuation_extra=0,
    required_positions=(),
    metric_access=(),
    organization_position=None,
    checked=None,
):
    items = (
        checked.items
        if checked
        else collect(value.messages, required_positions, metric_access, organization_position)
    )
    selected = list(items)
    decisions = []

    def frame():
        result = value.model_copy(update={"messages": [i.message for i in selected]})
        # UTF-8 byte bound includes tool arguments, schemas and per-message framing.
        payload = result.model_dump(mode="json", exclude_none=True, exclude={"continuation_token"})
        size = len(canonical(payload)) + len(result.messages) * 8 + continuation_extra
        return result, size

    result, size = frame()
    before = size
    for group in dict.fromkeys(i.group for i in selected if not i.required):
        if size <= limit and len(selected) <= RUN_CONTEXT_MESSAGES:
            break
        if value.continuation_token:
            break
        group_items = [i for i in selected if i.group == group]
        if any(i.required for i in group_items):
            continue
        old = size
        selected = [i for i in selected if i.group != group]
        result, size = frame()
        decisions.append(Compaction(group, old, size))
    if size > limit or len(selected) > RUN_CONTEXT_MESSAGES:
        raise ContextLimit()
    kept = {i.item_id for i in selected}
    selections = tuple(
        Selection(
            i.item_id,
            "selected" if i.item_id in kept else "omitted",
            "required" if i.required else "in_budget" if i.item_id in kept else "budget",
            kind=i.kind,
            trust=i.trust,
            source=i.source,
            group=i.group,
            role=i.message.role,
            byte_bound=i.byte_bound,
            access=i.access,
        )
        for i in items
    )
    return result, before, size, selections, tuple(decisions)


def prepare_input(
    tx,
    ctx: ContextRequest,
    binding,
    draft,
    limits,
    trusted,
    grants,
    catalog,
    *,
    variables,
    as_of: date,
    tools=None,
    continuation_extra=0,
    previous=None,
    output_schema=None,
    support_paths=(),
    question=None,
    registry_context=None,
    run_facts=None,
    preview_only=False,
    optimized=None,
    goal_anchor=None,
    child=False,
    tool_context=None,
):
    from compass_agent.promptops.template import render

    current = sources(tx, trusted.scope)
    search = binding.get("search")
    if search:
        current = {
            k: v
            for k, v in current.items()
            if k == search.get("connectionId") and v == search.get("connectionRevision")
        }
    available = tuple(t.function.name for t in draft.tools)
    if not current:
        available = tuple(t for t in available if t != "database_query")
    allow = grants.get("analysis") is True and grants.get("model") is True
    if not allow:
        raise ModelError("forbidden", 403)
    v3 = binding.get("answerProtocol") == 3
    tool_context = tool_context or {}
    actual_phase = tool_context.get("phase", ctx.phase)
    profile = resolve_profile(
        ctx.scope_profile,
        ctx.task,
        ctx.scene,
        "query" if v3 and ctx.phase != "identify" else ctx.phase,
        available=available,
        plugins=grants.get("plugins") is True,
        enabled=allow,
        registry=bool(binding.get("registry")),
        search=search,
    )
    declared = [t for t in draft.tools if t.function.name in profile.tools]
    from compass_agent.tools.catalog import TOOLS

    assembly = None
    plugin_pool = None
    skills = tool_context.get("skills") if not child else None
    if v3:
        from compass_agent.tools.assembler import ToolAssembler

        permitted = set(profile.tools) | {"final_answer"}
        if child:
            permitted.update(("report_to_parent", "read_tool_result"))
        if grants.get("plugins") is not True:
            permitted = {k for k in permitted if not k.startswith(("mcp_", "workflow_"))}
        plugin_pool = (
            tool_context.get("plugin_pool") if not child and grants.get("plugins") else None
        )
        if binding.get("memory") and not child and not tool_context.get("scheduled"):
            permitted.update(("memory_save", "memory_forget"))
            if binding.get("memoryVersion") != 2:
                permitted.add("memory_search")
            elif tool_context.get("memory_recall"):
                permitted.update(("memory_search", "memory_get"))
        permitted.discard("tool_search")
        if plugin_pool and plugin_pool.items.keys() <= permitted:
            if plugin_pool.items:
                permitted.add("tool_search")
        else:
            plugin_pool = None
        permitted.discard("run_skill_script")
        permitted.discard("load_skill")
        if skills and skills.packages and actual_phase == "work" and "load_skill" in available:
            if not skills.still_allowed(grants, database_read=bool(current)):
                raise ModelError("context_access_changed", 403)
            permitted.add("load_skill")
            if "run_skill_script" in available and grants.get("python_analysis"):
                permitted.add("run_skill_script")
            skills.freeze(ctx.scene, ctx.task, permitted)
        candidates = [d for d in draft.tools if d.function.name in permitted]
        assembly = ToolAssembler().assemble(
            candidates,
            scene=ctx.scene,
            phase=actual_phase,
            child=child,
            scheduled=tool_context.get("scheduled", False),
            selection=tool_context.get("selection"),
            defaults=tool_context.get("defaults", ()),
            plugin_pool=plugin_pool,
            skills=skills,
            flags={
                **binding.get("toolFlags", {}),
                "memory_recall": tool_context.get("memory_recall", False),
                "requires_plan": tool_context.get("requires_plan", False),
            },
            assets=tool_context.get("assets"),
            maintainer=grants.get("semantic_maintainer") is True,
            permission_count=len(draft.tools) - len(candidates),
        )
        declared = assembly.definitions
    names = {t.function.name for t in declared}
    usage = []
    if "database_query" in names:
        usage.append("shared/tools/database-query.md")
    if "schedule_read" in names:
        usage.append("shared/tools/schedule-guidance.md")
    if "create_workflow" in names:
        usage.append("shared/fragments/workflow.md")
    if binding.get("answerProtocol") in (2, 3):
        if "goal" in names:
            usage.append("shared/fragments/long-task.md")
        if "sub_agent" in names:
            usage.append("shared/fragments/delegation.md")
    paths = list(dict.fromkeys([*profile.paths, *support_paths, *usage]))
    if v3 and not child and ctx.phase != "identify":
        if actual_phase == "answer_stream":
            # 按冻结代次读取独立回答模板，业务材料仍走低信任用户消息和统一安全过滤。
            mode = "evidence" if tool_context.get("answer_mode") == "evidence" else "plain"
            paths = [f"support/answer/{mode}.md"]
        else:
            paths.append("support/answer/work.md")
    modern_memory = (
        binding.get("memoryVersion") == 2
        and binding.get("memory")
        and not child
        and ctx.phase != "identify"
    )
    if (
        modern_memory
        and binding.get("memoryExtension")
        and actual_phase == "answer_stream"
        and tool_context.get("memory_active")
    ):
        paths.append("shared/fragments/memory-extension.md")
    if (
        binding.get("memoryPrompts")
        and (modern_memory or tool_context.get("memory_block"))
        and not child
    ):
        paths.append("shared/fragments/memory-policy.md")
    files = exact(tx, binding, paths)
    receipts = [f.receipt() for f in files]
    definitions = [f"tools/{tool.name}.json" for tool in TOOLS if tool.name in names]
    receipts.extend(f.receipt() for f in exact(tx, binding, definitions))
    selected_metrics = []
    semantic = {"status": "unconfigured", "candidates": [], "excluded": []}
    required_positions = ()
    organization_position = None
    if draft.continuation_token:
        if not previous or not set(previous.get("tools", ())).issubset(available):
            raise ModelError("context_access_changed", 403)
        if any(current.get(k) != rev for k, rev in previous.get("sources", {}).items()):
            raise ModelError("context_access_changed", 403)
        # The provider validates its entire visible prefix, including the previous system message.
        receipts = previous["files"]
        if v3:
            current_names = [t.function.name for t in declared]
            if previous["tools"] != current_names[: len(previous["tools"])] or any(
                (not plugin_pool or n not in plugin_pool.activated)
                and (not skills or n not in skills.unlocked)
                for n in current_names[len(previous["tools"]) :]
            ):
                raise ModelError("context_access_changed", 403)
        else:
            declared = [t for t in draft.tools if t.function.name in previous["tools"]]
        if not grants.get("plugins") and (
            previous["skills"]
            or any(t.startswith(("mcp_", "workflow_")) for t in previous["tools"])
        ):
            raise ModelError("context_access_changed", 403)
        semantic = previous.get("semantic", semantic)
        metric_ids = previous["metrics"]
        metric_sources = previous.get("metricSources", {})
        profile_skills = previous["skills"]
        messages = list(draft.messages)
        used_sources = previous.get("sources", {})
        if "database_query" in [t.function.name for t in declared]:
            used_sources = {**used_sources, **current}
    else:
        sections = [render(f.path, f.body, variables) for f in files]
        if ctx.phase != "identify" and actual_phase != "answer_stream":
            (scene_catalog,) = exact(tx, binding, ["support/routing/scenes.json"])
            scene = json.loads(scene_catalog.body)["scenes"].get(ctx.scene, {})
            if sop := scene.get("sop"):
                sections.append(sop)
                receipts.append(scene_catalog.receipt())
        if v3 and actual_phase == "delivery_only":
            sections.append("预算即将耗尽，请根据现有结果单独调用 final_answer。")
        if v3 and "tool_search" in names and plugin_pool:
            sections.append(plugin_pool.hint)
        if "load_skill" in names and skills:
            sections.append(skills.block)
        memory_block = tool_context.get("memory_block")
        if (memory_block or modern_memory) and not child and not binding.get("memoryPrompts"):
            from compass_agent.context_runtime.memory_provider import POLICY

            sections.append(POLICY)
        prompt = "\n\n".join(sections)
        messages = [
            ChatMessage(role="system", content=prompt),
            *(m for m in draft.messages if m.role != "system"),
        ]
        # 与当前问题一起参与既有窗口计量，不新建假用户轮，也不改写会话原文。
        if memory_block and not child:
            for i in range(len(messages) - 1, 0, -1):
                if messages[i].role == "user":
                    messages[i] = messages[i].model_copy(
                        update={
                            "content": memory_block
                            + "\n\n"
                            + (
                                "<current_user_query>"
                                + (messages[i].content or "")
                                + "</current_user_query>"
                                if modern_memory
                                else (messages[i].content or "")
                            )
                        }
                    )
                    break
        dictionary = (
            None
            if child or search or binding.get("registry") or binding.get("registryIssue")
            else catalog.resolve(binding.get("dictionaryDigest"))
        )
        if registry_context and ctx.phase != "identify":
            semantic = {
                "status": (registry_context.get("resolution") or {}).get("status", "no_match"),
                "candidates": [],
                "excluded": [],
            }
            content = {
                "source": "publishedSemanticRegistry",
                "items": registry_context["items"],
                "previous_results": registry_context.get("results", []),
                "authorized_resolution": registry_context.get("resolution"),
                "requested_metrics": registry_context.get("requested_metrics", []),
            }
            if search:
                content.pop("previous_results")
            messages.insert(1, ChatMessage(role="user", content=canonical(content).decode()))
            required_positions = (1,)
            if decisions := registry_context.get("owner_clarifications"):
                owner_turn = max(i for i, message in enumerate(messages) if message.role == "user")
                names = {
                    item.get("asset_id"): item.get("name") for item in registry_context["items"]
                }
                confirmations = []
                for choice in decisions:
                    selected = (
                        choice.get("definition")
                        or names.get(choice.get("metric_id"))
                        or choice["metric_id"]
                    )
                    confirmations.append(f"「{choice['mention']}」使用：{selected}")
                latest = messages[owner_turn]
                messages[owner_turn] = latest.model_copy(
                    update={
                        "content": (latest.content or "")
                        + "\n\n我刚在本轮选择卡确认了以下口径，请按此完成原问题：\n"
                        + "\n".join(confirmations)
                    }
                )
        if dictionary and messages:
            question = question or next(
                (m.content or "" for m in reversed(messages) if m.role == "user"), ""
            )
            prior = [m.content or "" for m in draft.messages if m.role == "user"]
            if len(prior) > 1 and any(
                term in question for term in ("该指标", "这个指标", "同一口径", "上述指标")
            ):
                question = prior[-2][-2048:] + "\n" + question
            match = dictionary.match(question, trusted.scope, as_of, allowed_sources=set(current))
            selected_metrics = match.records
            semantic = {
                "status": match.status,
                "candidates": list(match.candidates),
                "excluded": list(match.excluded),
            }
            metric_data = {
                "source": "approvedMetricDictionary",
                "status": match.status,
                "candidates": list(match.candidates),
                "definitions": [
                    m.model_dump(mode="json", exclude={"tenant_id", "workspace_id"})
                    for m in selected_metrics
                ],
            }
            messages.insert(1, ChatMessage(role="user", content=canonical(metric_data).decode()))
            required_positions = (1,)
        if run_facts:
            messages = run_facts.messages(messages)
            if run_facts.organization:
                organization_position = 1
                required_positions = tuple(i + 1 for i in required_positions)
        used_sources = {m.source: current[m.source] for m in selected_metrics}
        metric_ids = [m.metric_id for m in selected_metrics]
        metric_sources = used_sources
        profile_skills = list(profile.skills)
    if child:
        # 子进程只能看到委派包和宿主提供的只读工具，不拼入父会话、术语或组织资料。
        messages = list(draft.messages)
        if not v3:
            declared = list(draft.tools)
        required_positions = (1,)
    if goal_anchor:
        # 锚点位于固定前缀中。变更时不能沿用旧的原生推理前缀。
        position = max((0, organization_position or 0, *required_positions)) + 1
        messages.insert(position, ChatMessage(role="user", content=goal_anchor))
        required_positions = (*required_positions, position)
    update: dict = {"messages": messages, "tools": declared}
    if output_schema:
        # The root delivery step formats accepted observations. Reserve its output
        # budget for the structured answer and artifact.
        update.update(
            output_format="schema",
            output_schema=output_schema,
            thinking=False,
            reasoning_effort=None,
        )
    if limits.max_output_tokens:
        update["max_tokens"] = min(draft.max_tokens, limits.max_output_tokens)
    value = draft.model_copy(update=update)
    private_bytes = continuation_extra
    if value.output_format != "text":
        from compass_agent.llm.litellm_chat import output_message

        protocol = ["shared/fragments/output-json.md"]
        if value.output_schema:
            protocol.append("shared/fragments/output-schema.md")
        protocol_files = exact(tx, binding, protocol)
        by_path = {f.path: f.body.rstrip("\n") for f in protocol_files}
        receipts.extend(f.receipt() for f in protocol_files)
        continuation_extra += len(canonical(output_message(value, by_path.__getitem__))) + 8
    limit = min(FRAME_BYTE_LIMIT, input_budget(limits, value.max_tokens))
    if preview_only or optimized is not None:
        from compass_agent.context_runtime.contracts import DraftFrame
        from compass_agent.context_runtime.optimizer import fingerprint

        fixed = max((0, organization_position or 0, *required_positions)) + 1
        if value.continuation_token and previous:
            fixed = previous.get("optimization", {}).get("fixedCount", fixed)
        frame = DraftFrame(value, fixed, continuation_extra, private_bytes, limit)
        if preview_only:
            return PreparedContext(value, {}, draft=frame)
        assert optimized is not None
        if fingerprint(frame) != optimized.fingerprint:
            raise ModelError("context_access_changed", 403)
        value = optimized.request
        if not value.continuation_token:
            continuation_extra -= private_bytes
        # 优化器已经选择了整轮。最终校验不能再次静默删除头部历史。
        if len(value.messages) > RUN_CONTEXT_MESSAGES:
            raise ContextLimit()
        from compass_agent.context_runtime.compaction import measure

        if measure(value, continuation_extra) > limit:
            raise ContextLimit()
    from dataclasses import replace

    from compass_agent.context_security.guard import ContextSecurityGuard

    # 续轮的固定前缀已由宿主验证，不能把工具历史或压缩交接当成用户命令。
    access = tuple(
        AccessRef(ctx.tenant_id, ctx.workspace_id, k, str(v)) for k, v in metric_sources.items()
    )
    candidates = collect(value.messages, required_positions, access, organization_position)
    for index, item in enumerate(candidates):
        body = item.message.content or ""
        if item.message.role == "assistant" or ('"source":"historyToolExchange"' in body):
            candidates[index] = replace(item, trust="observation")
        if '"source":"historySummary"' in body:
            candidates[index] = replace(item, kind="summary", trust="observation")
        if (goal_anchor and body == goal_anchor) or (child and index == 1):
            candidates[index] = replace(item, kind="delegation", trust="observation", access=())
    checked = ContextSecurityGuard().enforce(candidates, trusted.scope)
    value, before, after, selections, transforms = fit(
        value,
        limit,
        continuation_extra=continuation_extra,
        checked=checked,
    )
    if optimized and optimized.excluded_groups:
        checked = check_excluded(checked, optimized, trusted.scope)
    receipt = {
        "schemaVersion": 1,
        "generation": ctx.generation,
        "stepKey": ctx.step_key,
        "runId": ctx.run_id,
        "bindingVersion": ctx.binding_version,
        "dictionaryDigest": binding.get("dictionaryDigest"),
        "policyDigest": binding["policyDigest"],
        "principal": str(trusted.actor_user_id),
        "tenant": ctx.tenant_id,
        "workspace": ctx.workspace_id,
        "dataAsOf": as_of.isoformat(),
        "policyVersion": binding["policyVersion"],
        "task": ctx.task,
        "phase": ctx.phase,
        "scene": ctx.scene,
        "files": receipts,
        "skills": profile_skills,
        "tools": [t.function.name for t in declared],
        "sources": used_sources,
        "scopeProfile": ctx.scope_profile,
        "excluded": [list(p) for p in profile.excluded],
        "metrics": metric_ids,
        "semantic": semantic,
        "metricSources": metric_sources,
        "budget": {"method": "utf8_upper_bound", "before": before, "after": after, "limit": limit},
        "selections": [asdict(s) for s in selections],
        "compactions": [asdict(c) for c in transforms],
        "requestDigest": hashlib.sha256(
            canonical(value.model_dump(mode="json", exclude={"continuation_token"}))
        ).hexdigest(),
    }
    if binding.get("answerProtocol") in (2, 3):
        if assembly:
            if skills and (skills.block or skills.excluded):
                receipt["skillTrace"] = skills.trace()
            receipt["toolAssembly"] = assembly.trace
            receipt["toolPhase"] = actual_phase
        receipt["fixedPrefix"] = max((0, organization_position or 0, *required_positions)) + 1
        if draft.continuation_token and previous:
            receipt["fixedPrefix"] = previous.get("fixedPrefix", receipt["fixedPrefix"])
    if search:
        receipt["searchSnapshot"] = {
            k: search.get(k)
            for k in (
                "collectionDigest",
                "dataRelease",
                "knownAt",
                "timezone",
                "skillEnabled",
                "kinds",
            )
        }
        receipt["scenePack"] = {
            "digest": hashlib.sha256(canonical([f.receipt() for f in files])).hexdigest(),
            "bytes": sum(len(f.body.encode()) for f in files),
            "paths": [f.path for f in files],
        }
        for selection in receipt["selections"]:
            item = selection["item"]
            selection["layer"] = (
                "L0-L2"
                if selection["role"] == "system"
                else (
                    "L4"
                    if selection["role"] == "tool"
                    else "L1"
                    if str(item) in {str(p) for p in required_positions}
                    else "L3-L5"
                )
            )
    if optimized is not None:
        receipt["optimization"] = optimized.receipt
        receipt["budget"]["before"] = optimized.receipt["measuredUsage"]["before"]
    return PreparedContext(value, receipt, selections, transforms, checked=checked)


def require_tool_bindings(tx, run_id, trusted, tool_names, gateway_bindings=None):
    """Recheck frozen user asset identities before exposing or replaying their declarations."""
    from uuid import UUID

    from compass_agent.runtime.entities import AgentToolBinding
    from compass_agent.tools.mcp.entities import McpConnection
    from compass_agent.tools.mcp.repository import McpRepository
    from compass_agent.tools.mcp.service import tool_name
    from compass_agent.workflows.assets import WorkflowAsset
    from compass_agent.workflows.catalog import PREFIX

    # tool_search 的系统提示也引用了延迟连接。在暴露提示或恢复前复核整个冻结池，
    # 按连接批量查表，避免 256 个候选逐一访问数据库。
    names = set(tool_names)
    aliases = {n for n in names if n.startswith("mcp_")}
    bindings = {}
    connections = {}
    if aliases or "tool_search" in names:
        bindings = {
            b.alias: b
            for b in tx.scalars(
                select(AgentToolBinding).where(
                    AgentToolBinding.run_id == run_id,
                    AgentToolBinding.alias.startswith("mcp_", autoescape=True),
                )
            )
        }
        if "tool_search" in names:
            names.update(bindings)
        refs = {UUID(b.config_ref) for b in bindings.values() if b.config_ref}
        connections = {
            str(c.id): c
            for c in tx.scalars(
                select(McpConnection).where(McpConnection.id.in_(refs), *McpRepository.available())
            )
        }
    for name in names:
        if name.startswith("mcp_"):
            frozen = bindings.get(name)
            # 网关由服务端委托发现。只有当前授权目录与冻结的完整绑定一致，才不查询个人连接。
            if frozen and gateway_bindings and name in gateway_bindings:
                if {
                    k: v for k, v in frozen.binding.items() if k != "catalogOrdinal"
                } != gateway_bindings[name]:
                    raise ModelError("context_access_changed", 403)
                continue
            conn = connections.get(frozen.config_ref) if frozen and frozen.config_ref else None
            if (
                not frozen
                or not conn
                or not conn.enabled
                or conn.revision != frozen.config_revision
                or (conn.tenant_id, conn.workspace_id, conn.actor_user_id)
                != (trusted.scope.tenant_id, trusted.scope.workspace_id, trusted.actor_user_id)
                or name != tool_name(conn.id, frozen.original_name)
                or conn.tools["selected_tools"] != "all"
                and frozen.original_name not in conn.tools["selected_tools"]
            ):
                raise ModelError("context_access_changed", 403)
        elif name.startswith(PREFIX):
            try:
                identifier = UUID(hex=name.removeprefix(PREFIX))
            except ValueError:
                raise ModelError("context_access_changed", 403) from None
            asset = tx.get(WorkflowAsset, identifier)
            if (
                not asset
                or asset.status != "active"
                or (asset.tenant_id, asset.workspace_id, asset.owner_user_id)
                != (trusted.scope.tenant_id, trusted.scope.workspace_id, trusted.actor_user_id)
            ):
                raise ModelError("context_access_changed", 403)
