"""Context Runtime 固定绑定与四步上下文装配流水线（Collect -> Select -> Compact -> Assemble）。

核心边界（见 TECH_DESIGN.md §2.1 & §3）：
- ``pin(tx, reader, ...)`` 在 Run 受理事务内读取已提交代次并 Fail-Closed 校验必需路径与策略版本；
- ``prepare_input(...)`` 在单次逻辑步骤内完成：
  1. 范围与权限交集（``capabilityGrants`` + ``Profile.allowed_tools`` + Skill 依赖门控）；
  2. 通过 ``PromptReader`` 从固定 ``generation`` 精确加载逻辑片段与 ``tools/<name>.json`` 声明；
  3. 仅用可信标量变量执行单遍字面量渲染，用户输入与数据结果保持在非 system 角色；
  4. 结合只读指标词典召回可用口径（带来源与排除原因）；
  5. ``fit()`` 同时校验 192 KiB 帧上限、消息条数上限与模型 token 预算，并在活跃续接期间锁定前缀。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from time import perf_counter
from typing import Any

from sqlalchemy.orm import Session

from compass_agent.context_runtime.contracts import (
    FRAME_BYTE_LIMIT,
    Compaction,
    ContextItem,
    ContextLimit,
    ContextRequest,
    PreparedContext,
    Selection,
    SourceRef,
    estimate_tokens,
    utf8_bytes,
)
from compass_agent.context_runtime.profiles import (
    SUPPORTED_POLICY_VERSIONS,
    Profile,
    ScopeProfileConfig,
    resolve_profile,
)
from compass_agent.context_runtime.semantics import MetricDictionary, MetricMatchResult
from compass_agent.models.errors import ModelError
from compass_agent.promptops.catalog import (
    VARIABLES,
    allowed_variables_for_path,
    required_paths,
)
from compass_agent.promptops.errors import PromptOpsError
from compass_agent.promptops.reader import PromptReader
from compass_agent.promptops.template import render_template
from compass_agent.schemas import (
    RUN_CONTEXT_MESSAGES,
    RUN_STREAM_LIMITS,
    ChatMessage,
    GenerateInput,
    ToolDefinition,
)


def pin(
    session: Session,
    reader: PromptReader,
    *,
    metric_dictionary: MetricDictionary | None = None,
) -> dict[str, Any]:
    """在受理事务内固定当前生效代次与词典摘要；无基线或不兼容时 Fail-Closed 拒单。"""
    try:
        generation = reader.pin_current(session)
        info = reader.describe(session, generation)
        if info.policy_version not in SUPPORTED_POLICY_VERSIONS:
            raise ModelError("prompt_generation_incompatible", 503)
        req = sorted(required_paths(info.policy_version))
        manifest = reader.manifest_at(session, generation)
        missing = sorted(set(req) - set(manifest))
        if missing:
            raise ModelError("prompt_generation_incompatible", 503)
    except PromptOpsError as exc:
        raise ModelError(exc.code, exc.status) from None

    return {
        "schemaVersion": 1,
        "generation": info.id,
        "policyVersion": info.policy_version,
        "policyDigest": info.policy_digest,
        "manifestDigest": info.manifest_digest,
        "metricDictionaryDigest": metric_dictionary.digest if metric_dictionary else "none",
    }


def input_budget(
    *,
    model_input_limit: int | None = None,
    context_window: int | None = None,
    output_reserve: int = 2048,
    safety_margin: int = 32,
) -> int:
    """按模型可用输入上限、上下文窗口与输出预留计算本次请求的输入 token 预算。"""
    candidates: list[int] = []
    if model_input_limit is not None and model_input_limit > 0:
        candidates.append(model_input_limit)
    if context_window is not None and context_window > output_reserve:
        candidates.append(context_window - output_reserve)
    base = min(candidates) if candidates else 64_000
    return max(256, base - safety_margin)


def _filter_tools_and_skills(
    profile: Profile,
    available_tools: Mapping[str, ToolDefinition],
    *,
    capability_grants: Mapping[str, bool] | None,
    has_database_binding: bool,
) -> tuple[list[str], list[dict[str, str]], list[Any], list[dict[str, str]]]:
    """求阶段规则、注册工具、数据绑定与实时 capabilityGrants 的交集，并门控 Skill 依赖。"""
    grants = dict(capability_grants or {})
    selected_tools: list[str] = []
    excluded_tools: list[dict[str, str]] = []

    allowed_set = set(profile.allowed_tools)
    for name in sorted(available_tools):
        is_dynamic = name.startswith(("mcp_", "wf_"))
        if not is_dynamic and name not in allowed_set:
            excluded_tools.append({"tool": name, "reason": "phase_not_allowed"})
            continue
        if is_dynamic and profile.phase not in {"query", "analyze"}:
            excluded_tools.append({"tool": name, "reason": "phase_not_allowed"})
            continue
        if name == "database_query" and not has_database_binding:
            excluded_tools.append({"tool": name, "reason": "no_authorized_binding"})
            continue
        if name.startswith("mcp_") and grants.get("plugins") is False:
            excluded_tools.append({"tool": name, "reason": "capability_revoked"})
            continue
        if name in {"schedule_read", "schedule_write"} and grants.get("automations") is False:
            excluded_tools.append({"tool": name, "reason": "capability_revoked"})
            continue
        selected_tools.append(name)

    selected_tool_set = set(selected_tools)
    selected_skills = []
    excluded_skills: list[dict[str, str]] = []
    for skill in profile.candidate_skills:
        missing_grant = next(
            (g for g in skill.required_grants if grants.get(g) is False),
            None,
        )
        if missing_grant is not None:
            excluded_skills.append({"skill": skill.key, "reason": "capability_revoked"})
            continue
        missing_tool = next(
            (t for t in skill.required_tools if t not in selected_tool_set),
            None,
        )
        if missing_tool is not None:
            excluded_skills.append({"skill": skill.key, "reason": "missing_required_tool"})
            continue
        selected_skills.append(skill)

    return selected_tools, excluded_tools, selected_skills, excluded_skills


def collect(
    *,
    system_message: ChatMessage,
    system_source: SourceRef,
    history_messages: Sequence[ChatMessage],
    current_question: ChatMessage | None,
    tail_messages: Sequence[ChatMessage],
    metric_result: MetricMatchResult | None = None,
    output_protocol_message: ChatMessage | None = None,
) -> list[ContextItem]:
    """为系统指令、口径材料、历史回合、当前问题与工具观察打上分组、必要性与字节上界标签。"""
    items: list[ContextItem] = []

    def _add(
        item_id: str,
        kind: str,
        msg: ChatMessage,
        source: SourceRef,
        group: str,
        required: bool,
        trust: Any,
    ) -> None:
        items.append(
            ContextItem(
                item_id=item_id,
                kind=kind,
                message=msg,
                source=source,
                group=group,
                required=required,
                trust=trust,
                byte_bound=utf8_bytes(msg.model_dump(mode="json", exclude_none=True)),
            )
        )

    _add("system:main", "system", system_message, system_source, "system", True, "system_published")

    if output_protocol_message is not None:
        _add(
            "system:output_protocol",
            "output_protocol",
            output_protocol_message,
            SourceRef(kind="prompt", key="shared/policies.json", revision="output"),
            "system",
            True,
            "system_published",
        )

    if metric_result is not None:
        metric_text = metric_result.to_data_text()
        if metric_text:
            # 正式指标口径以数据角色输入（user 角色非系统指令），不污染系统角色信任边界
            metric_msg = ChatMessage(role="user", content=metric_text)
            metric_key = (
                ",".join(e.metric_id for e in metric_result.adopted)
                if metric_result.adopted
                else "ambiguous"
            )
            _add(
                "metric:context",
                "metric",
                metric_msg,
                SourceRef(
                    kind="metric", key=metric_key, revision=metric_result.dictionary_digest[:12]
                ),
                "metric",
                required=(metric_result.status == "ambiguous"),
                trust="authorized_data",
            )

    # 历史对话按 user/assistant 回合成组（可选，超预算时从最早整组裁剪）
    turn_idx = 0
    idx = 0
    while idx < len(history_messages):
        turn_idx += 1
        group_name = f"history:{turn_idx:03d}"
        msg = history_messages[idx]
        _add(
            f"{group_name}:u",
            "history",
            msg,
            SourceRef(kind="conversation", key=f"turn-{turn_idx}"),
            group_name,
            False,
            "user_input" if msg.role == "user" else "authorized_data",
        )
        idx += 1
        if idx < len(history_messages) and history_messages[idx].role == "assistant":
            ans = history_messages[idx]
            _add(
                f"{group_name}:a",
                "history",
                ans,
                SourceRef(kind="conversation", key=f"turn-{turn_idx}"),
                group_name,
                False,
                "authorized_data",
            )
            idx += 1

    if current_question is not None:
        _add(
            "question:current",
            "question",
            current_question,
            SourceRef(kind="conversation", key="current"),
            "current_turn",
            True,
            "user_input",
        )

    for obs_idx, msg in enumerate(tail_messages, 1):
        _add(
            f"obs:{obs_idx:03d}",
            "observation",
            msg,
            SourceRef(kind="conversation", key=f"step-{obs_idx}"),
            "current_turn",
            True,
            "authorized_data",
        )

    return items


def fit(
    items: Sequence[ContextItem],
    *,
    tools_bytes: int = 0,
    max_bytes: int = FRAME_BYTE_LIMIT,
    max_messages: int = RUN_CONTEXT_MESSAGES,
    max_tokens: int = 64_000,
    continuation_active: bool = False,
) -> tuple[list[ChatMessage], tuple[Selection, ...], tuple[Compaction, ...], int, int]:
    """按帧字节上限、消息条数上限与输入 token 预算确定性裁剪最早的可选整组。

    关键不变量：
    - 当 ``continuation_active=True`` 时锁定前缀，禁止改写已有消息，超限直接抛出 ``ContextLimit``；
    - 必要组（``required=True``）本身超限时直接抛出 ``ContextLimit``，绝不静默截断关键事实。
    """
    active = list(items)
    dropped_ids: set[str] = set()
    compactions: list[Compaction] = []

    def _measure(seq: list[ContextItem]) -> tuple[int, int, int]:
        msg_bytes = sum(it.byte_bound for it in seq) + 2 * len(seq) + 2
        total_bytes = msg_bytes + tools_bytes
        return total_bytes, len(seq), estimate_tokens(total_bytes)

    before_bytes, _, _ = _measure(active)
    before_tokens = estimate_tokens(before_bytes)

    while True:
        cur_bytes, cur_count, cur_tokens = _measure(active)
        if cur_bytes <= max_bytes and cur_count <= max_messages and cur_tokens <= max_tokens:
            break
        if continuation_active:
            # 活跃 provider continuation 严禁改动消息前缀
            raise ContextLimit()

        # 查找最早出现的可选分组并整组移除
        removable_group = next((it.group for it in active if not it.required), None)
        if removable_group is None:
            raise ContextLimit()

        before = cur_bytes
        removed = [it for it in active if it.group == removable_group]
        active = [it for it in active if it.group != removable_group]
        for it in removed:
            dropped_ids.add(it.item_id)
        after, _, _ = _measure(active)
        compactions.append(Compaction(group=removable_group, before=before, after=after))

    after_bytes, _, after_tokens = _measure(active)
    selections: list[Selection] = []
    for it in items:
        if it.item_id in dropped_ids:
            selections.append(
                Selection(
                    item=it.item_id,
                    decision="dropped",
                    reason="budget_compaction",
                    kind=it.kind,
                    trust=it.trust,
                    source=it.source,
                    group=it.group,
                    role=it.message.role,
                    byte_bound=it.byte_bound,
                    access=it.access,
                )
            )
        else:
            selections.append(
                Selection(
                    item=it.item_id,
                    decision="selected",
                    reason="required" if it.required else "within_budget",
                    kind=it.kind,
                    trust=it.trust,
                    source=it.source,
                    group=it.group,
                    role=it.message.role,
                    byte_bound=it.byte_bound,
                    access=it.access,
                )
            )

    return (
        [it.message.model_copy(deep=True) for it in active],
        tuple(selections),
        tuple(compactions),
        before_tokens,
        after_tokens,
    )


def prepare_input(
    session: Session,
    reader: PromptReader,
    ctx_request: ContextRequest,
    *,
    history_messages: Sequence[ChatMessage],
    current_question: ChatMessage | None,
    tail_messages: Sequence[ChatMessage] = (),
    available_tools: Mapping[str, ToolDefinition] | None = None,
    capability_grants: Mapping[str, bool] | None = None,
    has_database_binding: bool = False,
    allowed_bindings: frozenset[str] | None = None,
    scope_profiles: tuple[ScopeProfileConfig, ...] = (),
    metric_dictionary: MetricDictionary | None = None,
    route_prompt_override: str | None = None,
    requires_plan: bool = False,
    workflow_enabled: bool = False,
    schedule_tools_enabled: bool = False,
    tools_supported: bool = True,
    stream: bool = False,
    thinking: bool = False,
    controlled: bool = False,
    deepseek: bool = False,
    continuation_token: str | None = None,
    output_format: str = "text",
    output_schema: dict[str, Any] | None = None,
    max_tokens: int | None = None,
    model_input_limit: int | None = None,
    context_window: int | None = None,
    as_of: date | None = None,
) -> PreparedContext:
    """执行完整 Collect -> Select -> Compact -> Assemble，返回 GenerateInput 与审计收据。"""
    started = perf_counter()
    tools_map = dict(available_tools or {})

    profile = resolve_profile(
        (ctx_request.tenant_id, ctx_request.workspace_id),
        ctx_request.task,
        ctx_request.scene,
        ctx_request.phase,
        ctx_request.policy_version,
        scope_profiles=scope_profiles,
        deliverable=ctx_request.deliverable,
    )

    selected_tool_names, excluded_tools, selected_skills, excluded_skills = (
        _filter_tools_and_skills(
            profile,
            tools_map if tools_supported else {},
            capability_grants=capability_grants,
            has_database_binding=has_database_binding,
        )
    )

    # 收集本次需要从固定代次精确加载的全部逻辑路径
    logical_paths: list[str] = list(profile.logical_paths)
    for skill in selected_skills:
        if skill.logical_path not in logical_paths:
            logical_paths.append(skill.logical_path)
    if requires_plan and "shared/policies.json" not in logical_paths:
        logical_paths.append("shared/policies.json")
    if workflow_enabled and "shared/policies.json" not in logical_paths:
        logical_paths.append("shared/policies.json")
    if schedule_tools_enabled:
        sched_path = (
            "shared/tools/schedule-guidance.md"
            if tools_supported
            else "shared/tools/schedule-unavailable.md"
        )
        if sched_path not in logical_paths:
            logical_paths.append(sched_path)

    # 通过 PromptReader 按固定代次精确加载（含 SHA-256 与清单摘要核验）
    try:
        loaded_logical = reader.load_logical(session, ctx_request.generation, logical_paths)
        policy_prompt = reader.load_exact(
            session, ctx_request.generation, ("shared/policies.json",)
        )[0]
    except PromptOpsError as exc:
        raise ModelError(exc.code, exc.status) from None

    policies_doc = __import__("json").loads(policy_prompt.body).get("policies", {})

    # 仅使用可信服务端标量变量渲染已发布模板（绝不注入用户自由文本）
    today_str = (as_of or datetime.now(UTC).date()).isoformat()
    trusted_vars: dict[str, str] = {
        "period": ctx_request.period or today_str,
        "unit": ctx_request.unit or profile.default_unit,
        "audience": ctx_request.audience or profile.audience,
        "tool_limit": str(RUN_STREAM_LIMITS["toolsPerStep"]),
        "workflow_name": VARIABLES["workflow_name"].default or "已保存工作流",
    }

    system_sections: list[str] = []
    prompts_used: dict[str, int] = {}

    for lpath in logical_paths:
        item = loaded_logical[lpath]
        prompts_used[item.asset_path] = item.version
        if lpath == "shared/policies.json":
            continue
        allowed_vars = allowed_variables_for_path(item.asset_path, ctx_request.policy_version)
        rendered = render_template(item.text, trusted_vars, allowed_vars, path=item.asset_path)
        if rendered.strip():
            system_sections.append(rendered.strip())

    # 追加受管通用约束策略（计划、工作流、轮次上限）
    prompts_used[policy_prompt.path] = policy_prompt.version
    if requires_plan and isinstance(policies_doc.get("plan-required"), str):
        system_sections.append(policies_doc["plan-required"].strip())
    if workflow_enabled and isinstance(policies_doc.get("workflow"), str):
        system_sections.append(policies_doc["workflow"].strip())
    if isinstance(policies_doc.get("tool-limit"), str):
        system_sections.append(
            render_template(
                policies_doc["tool-limit"],
                trusted_vars,
                {"tool_limit": VARIABLES["tool_limit"]},
                path=policy_prompt.path,
            ).strip()
        )
    if route_prompt_override and route_prompt_override.strip():
        system_sections.append(route_prompt_override.strip())

    # 为选中的内建工具叠加已发布的 tools/<name>.json 描述、参数注释与示例
    from compass_agent.promptops.errors import IncompatibleGeneration

    wire_tools: list[ToolDefinition] = []
    for tname in selected_tool_names:
        base_def = tools_map[tname]
        if tname.startswith(("mcp_", "wf_")):
            wire_tools.append(base_def)
            continue
        try:
            overlaid, tool_ver = reader.tool_text(session, ctx_request.generation, tname, base_def)
            wire_tools.append(overlaid)
            prompts_used[tool_ver.path] = tool_ver.version
        except IncompatibleGeneration:
            # 仅允许旧快照缺独立工具 JSON 时回退代码声明；摘要损坏严格 Fail-Closed
            wire_tools.append(base_def)

    # 若要求结构化输出，从已发布 policies.json 注入受管输出协议（由适配器避免重复拼接）
    output_protocol_msg: ChatMessage | None = None
    if output_format != "text":
        import json as _json

        if output_schema is not None:
            tpl = str(policies_doc.get("output-schema") or "请严格按以下 JSON Schema 输出纯 JSON：")
            proto_text = f"{tpl.strip()}\n{_json.dumps(output_schema, ensure_ascii=False)}"
        else:
            proto_text = str(policies_doc.get("output-json") or "请仅输出一个合法 JSON 对象。")
        output_protocol_msg = ChatMessage(role="system", content=proto_text)

    # 指标口径语义召回（按租户、工作空间、生效期与授权连接过滤）
    question_text = (current_question.content or "") if current_question else ""
    metric_result = (
        metric_dictionary.match(
            question_text,
            tenant_id=ctx_request.tenant_id,
            workspace_id=ctx_request.workspace_id,
            as_of=as_of,
            allowed_bindings=allowed_bindings,
        )
        if metric_dictionary is not None and question_text
        else None
    )

    system_msg = ChatMessage(role="system", content="\n\n".join(system_sections))
    items = collect(
        system_message=system_msg,
        system_source=SourceRef(
            kind="prompt",
            key=f"generation:{ctx_request.generation}",
            revision=ctx_request.policy_version,
        ),
        history_messages=history_messages,
        current_question=current_question,
        tail_messages=tail_messages,
        metric_result=metric_result,
        output_protocol_message=output_protocol_msg,
    )

    out_tokens = max_tokens or (2048 if controlled else 8192)
    token_limit = input_budget(
        model_input_limit=model_input_limit,
        context_window=context_window,
        output_reserve=out_tokens,
    )
    tools_bytes = utf8_bytes([t.model_dump(mode="json") for t in wire_tools]) if wire_tools else 0
    continuation_active = continuation_token is not None

    fitted_messages, selections, compactions, before_tokens, after_tokens = fit(
        items,
        tools_bytes=tools_bytes,
        max_bytes=FRAME_BYTE_LIMIT,
        max_messages=RUN_CONTEXT_MESSAGES,
        max_tokens=token_limit,
        continuation_active=continuation_active,
    )

    request = GenerateInput(
        messages=fitted_messages,
        stream=stream,
        thinking=thinking and (not controlled or deepseek),
        reasoning_effort="low" if controlled and thinking and deepseek else None,
        tools=wire_tools,
        output_format=output_format,  # type: ignore[arg-type]
        output_schema=output_schema,
        max_tokens=out_tokens,
        continuation_token=continuation_token,
    )

    latency_ms = max(0, int((perf_counter() - started) * 1000))
    drop_reasons = sorted({s.reason for s in selections if s.decision == "dropped"})
    receipt: dict[str, Any] = {
        "schemaVersion": 1,
        "generation": ctx_request.generation,
        "policyVersion": ctx_request.policy_version,
        "policyDigest": ctx_request.policy_digest,
        "scopeProfile": profile.scope_profile,
        "task": profile.task,
        "scene": profile.scene,
        "phase": profile.phase,
        "deliverable": profile.deliverable,
        "promptsUsed": [{"path": p, "version": v} for p, v in sorted(prompts_used.items())],
        "logicalPaths": list(logical_paths),
        "skillsSelected": [s.key for s in selected_skills],
        "skillsExcluded": excluded_skills,
        "toolsSelected": selected_tool_names,
        "toolsExcluded": excluded_tools,
        "metricStatus": metric_result.status if metric_result else "no_dictionary",
        "metricIds": [e.metric_id for e in metric_result.adopted] if metric_result else [],
        "metricExcluded": (
            [{"metricId": e.metric_id, "reason": e.reason} for e in metric_result.excluded]
            if metric_result
            else []
        ),
        "tokensBefore": before_tokens,
        "tokensAfter": after_tokens,
        "tokensLimit": token_limit,
        "compactionCount": len(compactions),
        "dropReasons": drop_reasons,
        "continuationActive": continuation_active,
        "latencyMs": latency_ms,
    }
    return PreparedContext(
        request=request,
        receipt=receipt,
        selections=selections,
        compactions=compactions,
    )
