"""Deterministic, permission-first per-step tool supply with prefix-stable Tool Search."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Literal
from uuid import UUID

from compass_agent.schemas import TOOL_CATALOG_LIMIT, ToolDefinition
from compass_agent.tools.contracts import RegisteredTool, ToolRejected, json_bytes
from compass_agent.tools.registry import TOOL_DECLARATION_BYTES_LIMIT

USER_SELECTED_EXTENSION_LIMIT = 12
L1_LIGHT_SCENES = frozenset({"SC-01", "SC-08", "SC-16", "SC-21", "SC-33", "SC-37", "SC-39"})
DIRECT_STREAM_SCENES = frozenset({"SC-33", "SC-37", "SC-39", "SC-41"})
MULTI_TURN_READ_SCENES = frozenset({"SC-34"})
AUTOMATION_SCENES = frozenset({"SC-29", "SC-30"})
ADMIN_CONFIG_SCENES = frozenset({"SC-36", "SC-38"})


@dataclass(frozen=True, slots=True)
class AssemblyInput:
    """Immutable per-Run work-entry snapshot (session flags frozen at identify -> work)."""

    scope_profile: str
    task: str
    scene_id: str
    phase: str  # "identify" | "plan" | "query" | "analyze" | "answer_stream"
    turn_purpose: str = "work"  # "work" | "verify"
    delivery_only: bool = False
    caller_role: str = "root"  # "root" | "subagent" | "scheduler"
    plugins_permitted: bool = True
    is_semantic_maintainer: bool = False
    requires_plan: bool = False
    has_active_plan: bool = False  # Frozen at work entry to keep prefix 100% stable
    has_active_goal: bool = False  # Frozen at work entry to keep prefix 100% stable
    has_semantic_draft: bool = False  # Frozen at work entry to keep prefix 100% stable
    selected_packs: frozenset[str] = frozenset()
    selected_workflow_ids: frozenset[UUID] = frozenset()
    selected_mcp_server_ids: frozenset[UUID] = frozenset()
    default_mcp_server_ids: frozenset[UUID] = frozenset()
    mcp_loading_modes: Mapping[UUID, str] = field(default_factory=dict)
    tool_search_mode: Literal["auto", "always", "off"] = "auto"
    tool_search_eager_limit: int = 6
    tool_search_eager_bytes: int = 16384
    discovered_tool_names: tuple[str, ...] = ()
    scope_ceiling: frozenset[str] | None = None
    scope_plugin_prefixes: tuple[str, ...] = ()
    skill_recommended: frozenset[str] = frozenset()  # Entry-frozen slash skill tools
    runtime_skill_tools: tuple[str, ...] = ()  # Mid-run load_skill unlocked tools (tail-appended)
    has_selected_skills: bool = False
    has_eligible_skills: bool = False
    has_script_skills: bool = False
    required_tools: frozenset[str] = frozenset()
    strict_core_budget: bool = False


@dataclass(frozen=True, slots=True)
class ExposedToolTrace:
    name: str
    channel: str  # "always_on" | "scene_routed" | "user_selected" | "tool_search_activated"
    pack: str


@dataclass(frozen=True, slots=True)
class ToolAssemblyTrace:
    authorized_count: int
    exposed_count: int
    deferred_count: int
    excluded_count: int
    permission_filtered_count: int
    declaration_bytes: int
    declaration_tokens: int
    exposed: tuple[ExposedToolTrace, ...]
    deferred: tuple[str, ...]
    excluded: tuple[tuple[str, str], ...]
    tool_search_active: bool = False
    tool_search_mode: Literal["auto", "always", "off"] = "auto"
    deferred_universe_count: int = 0
    activated_deferred_count: int = 0
    full_declaration_tokens: int = 0
    saved_declaration_tokens: int = 0
    token_saving_ratio: float = 0.0
    prefix_digest: str = ""


@dataclass(frozen=True, slots=True)
class ToolAssemblyResult:
    definitions: list[ToolDefinition]
    authorized_pool: Mapping[str, RegisteredTool]
    deferred_pool: Mapping[str, RegisteredTool]
    trace: ToolAssemblyTrace
    deferred_universe: Mapping[str, RegisteredTool] = field(default_factory=dict)


def eligible_for_subagent(entry: RegisteredTool) -> bool:
    if entry.governance.pack == "subagent_base":
        return True
    return (
        entry.governance.subagent_allowed
        and entry.policy.effect == "read_only"
        and entry.policy.approval == "none"
        and not entry.local_effect
        and not entry.completion
        and not getattr(entry.binding, "orchestrates", False)
    )


def _matches_user_selected(entry: RegisteredTool, ctx: AssemblyInput) -> bool:
    gov = entry.governance
    if ctx.caller_role == "subagent":
        return False
    if entry.name == "python_analysis" and "python_sandbox" in ctx.selected_packs:
        return True
    if gov.channel != "user_selected":
        return False
    if gov.pack == "long_task":
        return "long_task" in ctx.selected_packs or ctx.has_active_goal or ctx.scene_id == "SC-40"
    if gov.pack == "workflow_pack":
        return "workflow_pack" in ctx.selected_packs or ctx.scene_id in AUTOMATION_SCENES
    if gov.pack == "semantic_govern":
        return (
            "semantic_govern" in ctx.selected_packs
            or ctx.scene_id in ADMIN_CONFIG_SCENES
            or ctx.has_semantic_draft
        )
    if gov.pack == "user_extension":
        wf_id = getattr(entry, "workflow_id", None)
        mcp_id = getattr(entry, "mcp_server_id", None)
        if wf_id is not None and wf_id in ctx.selected_workflow_ids:
            return True
        if mcp_id is not None and mcp_id in ctx.selected_mcp_server_ids:
            return True
    return False


def _matches_scene_routed(entry: RegisteredTool, ctx: AssemblyInput) -> bool:
    gov = entry.governance
    if entry.name in ctx.skill_recommended:
        return True
    if ctx.scene_id in MULTI_TURN_READ_SCENES and entry.name == "python_analysis":
        return True
    if entry.name == "todo_write":
        return ctx.scene_id not in L1_LIGHT_SCENES or ctx.requires_plan or ctx.has_active_plan
    if gov.default_scenes and ctx.scene_id in gov.default_scenes:
        return True
    if gov.default_tasks and ctx.task in gov.default_tasks and not gov.default_scenes:
        return True
    return False


def should_direct_stream(ctx: AssemblyInput) -> bool:
    """Pure clarification / out-of-scope / restricted scenes bypass the work tool turn."""
    explicit_mcp = ctx.selected_mcp_server_ids - ctx.default_mcp_server_ids
    return (
        ctx.caller_role == "root"
        and ctx.scene_id in DIRECT_STREAM_SCENES
        and not ctx.selected_packs
        and not ctx.selected_workflow_ids
        and not explicit_mcp
        and not ctx.has_active_goal
        and not ctx.has_selected_skills
        and not ctx.required_tools
    )


def partition_mcp_tools(
    mcp_entries: list[RegisteredTool],
    *,
    mode: Literal["auto", "always", "off"],
    loading_modes: Mapping[UUID, str],
    eager_limit: int,
    eager_bytes: int,
) -> tuple[list[RegisteredTool], dict[str, RegisteredTool]]:
    """Split user MCP tools into Eager extensions vs the authorized deferred universe."""
    always_load: list[RegisteredTool] = []
    auto_group: list[RegisteredTool] = []
    deferred_universe: dict[str, RegisteredTool] = {}

    for entry in sorted(mcp_entries, key=lambda e: e.name):
        mcp_id = getattr(entry, "mcp_server_id", None)
        conn_mode = loading_modes.get(mcp_id, "auto") if mcp_id is not None else "auto"
        if mode == "off":
            always_load.append(entry)
        elif conn_mode == "always_load":
            always_load.append(entry)
        elif conn_mode == "deferred" or mode == "always":
            deferred_universe[entry.name] = entry
        else:
            auto_group.append(entry)

    if auto_group:
        combined = always_load + auto_group
        total_bytes = sum(
            len(json_bytes(e.definition.model_dump())) for e in combined if e.definition is not None
        )
        if len(combined) <= eager_limit and total_bytes <= eager_bytes:
            always_load = combined
        else:
            for entry in auto_group:
                deferred_universe[entry.name] = entry
    return always_load, deferred_universe


def assemble_step(
    entries: Mapping[str, RegisteredTool],
    ctx: AssemblyInput,
) -> ToolAssemblyResult:
    # Step 1: Hard permission, maintainer capability, scope ceiling & caller-role filtering
    authorized: dict[str, RegisteredTool] = {}
    excluded: list[tuple[str, str]] = []
    permission_filtered = 0

    for name, entry in entries.items():
        if entry.definition is None:
            continue
        if not ctx.plugins_permitted and name.startswith(("mcp_", "workflow_")):
            permission_filtered += 1
            continue
        if entry.governance.requires_semantic_maintainer and not ctx.is_semantic_maintainer:
            permission_filtered += 1
            continue
        if ctx.scope_ceiling is not None:
            if name not in ctx.scope_ceiling and not name.startswith(ctx.scope_plugin_prefixes):
                permission_filtered += 1
                continue
        if ctx.caller_role == "subagent":
            if entry.name == "final_answer" or not eligible_for_subagent(entry):
                excluded.append((name, "role"))
                continue
        else:
            if entry.governance.pack == "subagent_base":
                excluded.append((name, "role"))
                continue
        if ctx.caller_role == "scheduler" and not entry.governance.scheduler_allowed:
            excluded.append((name, "role"))
            continue
        # Older workers built governance objects before this opt-in flag existed.
        # Skills and deferred-tool activation cannot grant user intent.
        if getattr(entry.governance, "requires_explicit_intent", False) and (
            name not in ctx.required_tools
        ):
            excluded.append((name, "intent"))
            continue
        authorized[name] = entry

    # Step 2: Phase convergence gate (identify / verify / answer_stream / delivery_only)
    if ctx.phase in {"identify", "answer_stream"} or ctx.turn_purpose == "verify":
        for name in authorized:
            excluded.append((name, "stage"))
        trace = ToolAssemblyTrace(
            authorized_count=len(authorized),
            exposed_count=0,
            deferred_count=0,
            excluded_count=len(excluded),
            permission_filtered_count=permission_filtered,
            declaration_bytes=2,
            declaration_tokens=1,
            exposed=(),
            deferred=(),
            excluded=tuple(excluded),
            tool_search_mode=ctx.tool_search_mode,
        )
        return ToolAssemblyResult([], authorized, {}, trace, {})

    if ctx.delivery_only:
        completion_defs: list[ToolDefinition] = []
        exposed_items: list[ExposedToolTrace] = []
        for name, entry in authorized.items():
            if entry.completion and entry.definition is not None:
                completion_defs.append(entry.definition.model_copy(deep=True))
                exposed_items.append(ExposedToolTrace(name, "always_on", entry.governance.pack))
            else:
                excluded.append((name, "stage"))
        raw_bytes = len(json_bytes([d.model_dump() for d in completion_defs]))
        tokens = max(1, raw_bytes // 4)
        trace = ToolAssemblyTrace(
            authorized_count=len(authorized),
            exposed_count=len(completion_defs),
            deferred_count=0,
            excluded_count=len(excluded),
            permission_filtered_count=permission_filtered,
            declaration_bytes=raw_bytes,
            declaration_tokens=tokens,
            exposed=tuple(exposed_items),
            deferred=(),
            excluded=tuple(excluded),
            tool_search_mode=ctx.tool_search_mode,
            full_declaration_tokens=tokens,
        )
        return ToolAssemblyResult(completion_defs, authorized, {}, trace, {})

    # Step 3: Three-channel deterministic partition + Eager/Deferred MCP split
    always_on_list: list[RegisteredTool] = []
    user_static_list: list[RegisteredTool] = []
    workflow_ext_list: list[RegisteredTool] = []
    mcp_ext_list: list[RegisteredTool] = []
    scene_routed_list: list[RegisteredTool] = []
    deferred_candidates: dict[str, RegisteredTool] = {}
    auto_workflow_fallback: list[RegisteredTool] = []

    for name, entry in authorized.items():
        gov = entry.governance
        if ctx.caller_role == "subagent" or gov.channel == "always_on":
            always_on_list.append(entry)
        elif _matches_user_selected(entry, ctx):
            if gov.pack == "user_extension":
                if getattr(entry, "mcp_server_id", None) is not None:
                    mcp_ext_list.append(entry)
                else:
                    workflow_ext_list.append(entry)
            else:
                user_static_list.append(entry)
        elif (name in ctx.required_tools and gov.pack != "user_extension") or (
            gov.channel == "scene_routed" and _matches_scene_routed(entry, ctx)
        ):
            scene_routed_list.append(entry)
        elif (
            name.startswith("workflow_")
            and ctx.scene_id in AUTOMATION_SCENES
            and not ctx.selected_workflow_ids
            and len(auto_workflow_fallback) < 4
        ):
            auto_workflow_fallback.append(entry)
        else:
            deferred_candidates[name] = entry
            if gov.channel == "scene_routed":
                excluded.append((name, "scene"))

    eager_mcp_list, deferred_universe = partition_mcp_tools(
        mcp_ext_list,
        mode=ctx.tool_search_mode,
        loading_modes=ctx.mcp_loading_modes,
        eager_limit=ctx.tool_search_eager_limit,
        eager_bytes=ctx.tool_search_eager_bytes,
    )

    if not deferred_universe:
        filtered_always_on: list[RegisteredTool] = []
        for entry in always_on_list:
            if entry.name == "tool_search":
                excluded.append(("tool_search", "no_deferred_tools"))
            else:
                filtered_always_on.append(entry)
        always_on_list = filtered_always_on

    available_skill_tools = {
        "load_skill": ctx.has_eligible_skills,
        "run_skill_script": ctx.has_script_skills,
    }
    for name, available in available_skill_tools.items():
        if not available and name in authorized:
            always_on_list = [entry for entry in always_on_list if entry.name != name]
            excluded.append((name, "no_eligible_skills"))

    user_ext_sorted = sorted(
        workflow_ext_list + eager_mcp_list + auto_workflow_fallback, key=lambda e: e.name
    )
    for overflow_ext in user_ext_sorted[USER_SELECTED_EXTENSION_LIMIT:]:
        deferred_candidates[overflow_ext.name] = overflow_ext
        excluded.append((overflow_ext.name, "budget"))
    capped_ext = user_ext_sorted[:USER_SELECTED_EXTENSION_LIMIT]

    prefix_plan: list[tuple[RegisteredTool, str]] = [
        *((entry, "always_on") for entry in always_on_list),
        *((entry, "user_selected") for entry in user_static_list),
        *((entry, "user_selected") for entry in capped_ext),
        *((entry, "scene_routed") for entry in scene_routed_list),
    ]
    prefix_names = list(dict.fromkeys(entry.name for entry, _ in prefix_plan))
    prefix_digest = sha256(json_bytes(prefix_names)).hexdigest()[:16]

    activated_deferred: list[RegisteredTool] = [
        deferred_universe[name]
        for name in dict.fromkeys(ctx.discovered_tool_names)
        if name in deferred_universe
    ]
    prefix_name_set = set(prefix_names)
    activated_skill_entries: list[RegisteredTool] = [
        authorized[name]
        for name in dict.fromkeys(ctx.runtime_skill_tools)
        if name in authorized and name not in prefix_name_set
    ]
    ordered_plan: list[tuple[RegisteredTool, str]] = [
        *prefix_plan,
        *((entry, "skill_activated") for entry in activated_skill_entries),
        *((entry, "tool_search_activated") for entry in activated_deferred),
    ]

    # Step 4: Enforce <= 32 slots and <= 64 KiB declaration budget
    selected_defs: list[ToolDefinition] = []
    exposed_trace: list[ExposedToolTrace] = []
    seen_names: set[str] = set()
    encoded_bytes = 2
    for entry, channel_source in ordered_plan:
        if entry.name in seen_names:
            continue
        seen_names.add(entry.name)
        assert entry.definition is not None
        candidate_def = entry.definition
        extra_bytes = len(json_bytes(candidate_def.model_dump())) + bool(selected_defs)
        if (
            len(selected_defs) < TOOL_CATALOG_LIMIT
            and encoded_bytes + extra_bytes <= TOOL_DECLARATION_BYTES_LIMIT
        ):
            encoded_bytes += extra_bytes
            selected_defs.append(candidate_def)
            exposed_trace.append(
                ExposedToolTrace(entry.name, channel_source, entry.governance.pack)
            )
        elif ctx.strict_core_budget and channel_source == "always_on":
            raise ToolRejected("tool_catalog_limit")
        else:
            deferred_candidates[entry.name] = entry
            excluded.append((entry.name, "budget"))

    exposed_name_set = {t.function.name for t in selected_defs}
    for name, entry in deferred_universe.items():
        if name not in exposed_name_set:
            deferred_candidates[name] = entry

    raw_bytes = encoded_bytes
    decl_tokens = max(1, raw_bytes // 4)
    activated_count = sum(1 for item in exposed_trace if item.channel == "tool_search_activated")
    if deferred_universe:
        full_defs = [
            *(d for d in selected_defs if d.function.name != "tool_search"),
            *(
                e.definition
                for name, e in deferred_universe.items()
                if e.definition is not None and name not in exposed_name_set
            ),
        ]
        full_bytes = max(raw_bytes, len(json_bytes([d.model_dump() for d in full_defs])))
        full_tokens = max(decl_tokens, full_bytes // 4)
        saved_tokens = max(0, full_tokens - decl_tokens)
        saving_ratio = round(saved_tokens / max(1, full_tokens), 4)
    else:
        full_tokens = decl_tokens
        saved_tokens = 0
        saving_ratio = 0.0

    searchable_deferred = (
        {name: entry for name, entry in deferred_universe.items() if name not in exposed_name_set}
        if deferred_universe
        else deferred_candidates
    )

    trace = ToolAssemblyTrace(
        authorized_count=len(authorized),
        exposed_count=len(selected_defs),
        deferred_count=len(searchable_deferred),
        excluded_count=len(excluded),
        permission_filtered_count=permission_filtered,
        declaration_bytes=raw_bytes,
        declaration_tokens=decl_tokens,
        exposed=tuple(exposed_trace),
        deferred=tuple(searchable_deferred.keys()),
        excluded=tuple(excluded),
        tool_search_active=bool(deferred_universe),
        tool_search_mode=ctx.tool_search_mode,
        deferred_universe_count=len(deferred_universe),
        activated_deferred_count=activated_count,
        full_declaration_tokens=full_tokens,
        saved_declaration_tokens=saved_tokens,
        token_saving_ratio=saving_ratio,
        prefix_digest=prefix_digest,
    )
    return ToolAssemblyResult(
        selected_defs, authorized, searchable_deferred, trace, deferred_universe
    )
