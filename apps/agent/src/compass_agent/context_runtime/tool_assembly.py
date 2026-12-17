"""Bind the pure assembler to frozen Run state, current authorization, and Tool Search."""

from __future__ import annotations

from dataclasses import asdict, replace
from time import perf_counter
from uuid import UUID

from compass_agent.context_runtime.source_access import read_private, save_private, upsert_private
from compass_agent.execution_context import execution_path
from compass_agent.schemas import TOOL_CATALOG_LIMIT
from compass_agent.tools.assembler import AssemblyInput, assemble_step, partition_mcp_tools
from compass_agent.tools.contracts import (
    ExecutionReceipt,
    RegisteredTool,
    ToolGovernance,
    ToolPolicy,
    json_bytes,
)
from compass_agent.tools.registry import (
    TOOL_DECLARATION_BYTES_LIMIT,
    bounded_payload,
    parse_arguments,
)
from compass_agent.tools.tool_search_engine import (
    build_deferred_catalog_hint,
    display_label_for_entry,
    extract_tool_display_meta,
    search_deferred_pool,
    summarize_available_servers,
)


def _tool_search_settings(journal) -> tuple[str, int, int]:
    store = getattr(journal, "store", None)
    settings = getattr(store, "source_settings", None)
    mode = getattr(settings, "compass_tool_search_mode", "auto")
    if mode not in {"auto", "always", "off"}:
        mode = "auto"
    limit = int(getattr(settings, "compass_tool_search_eager_limit", 6))
    byte_limit = int(getattr(settings, "compass_tool_search_eager_bytes", 16384))
    return mode, limit, byte_limit


def _effective_mcp_ids(journal) -> tuple[frozenset[UUID], frozenset[UUID], dict[UUID, str]]:
    selection = getattr(journal, "tool_selection", None) or {}
    explicit = frozenset(UUID(str(v)) for v in selection.get("mcpServerIds", []))
    defaults = frozenset(getattr(journal, "default_mcp_server_ids", frozenset()))
    effective = explicit | defaults
    modes = dict(getattr(journal, "mcp_loading_modes", None) or {})
    return effective, defaults, modes


def freeze_work_entry(
    journal,
    *,
    requires_plan=False,
    is_semantic_maintainer=False,
    required_tools=(),
    scope_profile: str = "platform",
    task: str = "data_analysis",
    scene_id: str = "SC-01",
    grants: dict | None = None,
):
    path = execution_path.get()
    key = f"tools/v3/work-entry/{path}"
    with journal.store.transaction() as tx:
        _, run = journal.store.lock(tx, journal.run_id)
        journal.store.require_epoch(run, journal.epoch)
        if read_private(journal.store, tx, journal.run_id, key) is None:
            from compass_agent.goal.controller import open_goal
            from compass_agent.schemas import TrustedContext
            from compass_agent.semantic.service import has_session_draft
            from compass_agent.skills.runtime import (
                derive_capability_grants,
                freeze_skill_work_entry,
            )

            active_goal = open_goal(tx, run.session_id)
            effective_mcp, _, loading_modes = _effective_mcp_ids(journal)
            mode, eager_limit, eager_bytes = _tool_search_settings(journal)
            mcp_entries = [
                entry
                for entry in (getattr(journal, "tool_entries", None) or {}).values()
                if getattr(entry, "mcp_server_id", None) in effective_mcp
                and entry.definition is not None
            ]
            _, deferred_universe = partition_mcp_tools(
                mcp_entries,
                mode=mode,  # type: ignore[arg-type]
                loading_modes=loading_modes,
                eager_limit=eager_limit,
                eager_bytes=eager_bytes,
            )
            deferred_hint = build_deferred_catalog_hint(deferred_universe.values())
            caller_role = (
                "subagent" if path != "root" else "scheduler" if journal.scheduled else "root"
            )
            freeze_skill_work_entry(
                journal,
                tx,
                run,
                path,
                scope_profile=scope_profile,
                task=task,
                scene_id=scene_id,
                caller_role=caller_role,
                capability_grants=derive_capability_grants(journal, grants),
            )
            frozen = {
                "has_active_plan": bool(journal.entry_plan_active),
                "has_active_goal": bool(active_goal and active_goal.status in {"active", "paused"}),
                "has_semantic_draft": is_semantic_maintainer
                and has_session_draft(
                    journal, tx, run, TrustedContext.model_validate(run.config_snapshot["context"])
                ),
                "requires_plan": requires_plan,
                "required_tools": list(required_tools),
                "deferred_catalog_hint": deferred_hint,
            }
            save_private(journal.store, tx, run, key, frozen, [])


def read_discovered_tools(journal, tx, path: str) -> tuple[str, ...]:
    mem = getattr(journal, "discovered_tools_by_path", None) or {}
    if getattr(journal, "store", None) is not None and tx is not None:
        saved = read_private(journal.store, tx, journal.run_id, f"tools/v3/discovered/{path}")
        if isinstance(saved, dict) and isinstance(saved.get("names"), list):
            return tuple(str(v) for v in saved["names"])
        if isinstance(saved, list):
            return tuple(str(v) for v in saved)
    return tuple(mem.get(path, ()))


def assemble(journal, tx, ctx, draft, grants, *, requires_plan=False):
    path = execution_path.get()
    frozen = (
        read_private(journal.store, tx, journal.run_id, f"tools/v3/work-entry/{path}")
        if getattr(journal, "store", None) is not None and tx is not None
        else None
    ) or {}
    selection = journal.tool_selection
    turn = getattr(journal, "answer_turn", {}).get(path, {})
    effective_mcp, default_mcp, loading_modes = _effective_mcp_ids(journal)
    mode, eager_limit, eager_bytes = _tool_search_settings(journal)
    discovered_names = read_discovered_tools(journal, tx, path)
    from compass_agent.skills.package import load_generation_manifests
    from compass_agent.skills.runtime import read_skill_runtime_state

    skill_entry, skill_active = read_skill_runtime_state(journal, tx, path)
    slash_recommended = frozenset(str(v) for v in skill_entry.get("slash_recommended_tools", ()))
    slash_preloaded_set = set(skill_entry.get("slash_preloaded", ()))
    runtime_skill_tools: list[str] = []
    skill_gen = int(skill_entry.get("generation") or 0)
    if tx is not None and skill_gen > 0 and skill_active.get("activated"):
        manifests = load_generation_manifests(tx, skill_gen)
        for cid in skill_active.get("activated", ()):
            if cid in slash_preloaded_set:
                continue
            spec = manifests.get(cid)
            if spec:
                for tool_name in spec.recommended_tools:
                    if tool_name not in runtime_skill_tools and tool_name not in slash_recommended:
                        runtime_skill_tools.append(tool_name)
        active_meta = getattr(journal, "active_skill_meta", None)
        if active_meta is None:
            active_meta = {}
            journal.active_skill_meta = active_meta
        last_cid = skill_active["activated"][-1]
        if last_cid in manifests:
            active_meta[path] = {
                "skill_id": last_cid,
                "skill_title": manifests[last_cid].title,
                "generation": skill_gen,
            }

    skill_hints = getattr(journal, "skill_catalog_hints", None)
    if skill_hints is None:
        skill_hints = {}
        journal.skill_catalog_hints = skill_hints
    hint_parts = [
        p
        for p in (
            skill_entry.get("l1_catalog_markdown", ""),
            skill_entry.get("slash_preload_markdown", ""),
        )
        if p
    ]
    skill_hints[path] = "\n\n".join(hint_parts) if hint_parts else None

    has_eligible = (
        bool(skill_entry.get("eligible_ids"))
        if skill_entry
        else ("load_skill" in (getattr(journal, "tool_entries", None) or {}))
    )
    inputs = AssemblyInput(
        scope_profile=ctx.scope_profile,
        task=ctx.task,
        scene_id=ctx.scene,
        phase="answer_stream" if turn.get("purpose") == "answer_stream" else ctx.phase,
        turn_purpose=turn.get("purpose", "work"),
        delivery_only=turn.get("delivery_only", False),
        caller_role="subagent" if path != "root" else "scheduler" if journal.scheduled else "root",
        plugins_permitted=grants.get("plugins") is True,
        is_semantic_maintainer=grants.get("semantic_maintainer") is True,
        selected_packs=frozenset(selection.get("packs", [])),
        selected_workflow_ids=frozenset(UUID(v) for v in selection.get("workflowIds", [])),
        selected_mcp_server_ids=effective_mcp,
        default_mcp_server_ids=default_mcp,
        mcp_loading_modes=loading_modes,
        tool_search_mode=mode,  # type: ignore[arg-type]
        tool_search_eager_limit=eager_limit,
        tool_search_eager_bytes=eager_bytes,
        discovered_tool_names=discovered_names,
        skill_recommended=slash_recommended,
        runtime_skill_tools=tuple(runtime_skill_tools),
        has_selected_skills=bool(slash_preloaded_set or selection.get("skillIds")),
        has_eligible_skills=has_eligible,
        has_script_skills=bool(skill_entry.get("has_script_skills")),
        has_active_plan=bool(frozen.get("has_active_plan")),
        has_active_goal=bool(frozen.get("has_active_goal")),
        has_semantic_draft=bool(frozen.get("has_semantic_draft")),
        requires_plan=bool(frozen.get("requires_plan", requires_plan)),
        required_tools=frozenset(frozen.get("required_tools", ())),
        strict_core_budget=(
            path == "root"
            and not journal.scheduled
            and (getattr(journal, "context_binding", None) or {}).get("memoryReadPolicy") == 1
        ),
    )
    available = {t.function.name: t for t in draft.tools}
    entries = {
        name: replace(e, definition=available[name])
        for name, e in journal.tool_entries.items()
        if name in available
    }
    if path != "root" and "report_to_parent" in available:
        # The supervisor executes this primitive. Reserve its declaration inside
        # the same slot/byte budget as the child's inherited read-only tools.
        report = RegisteredTool(
            "report_to_parent",
            available["report_to_parent"],
            ToolPolicy(),
            None,
            parse_arguments,
            lambda *_: None,
            bounded_payload,
            governance=ToolGovernance(channel="always_on", pack="subagent_base"),
        )
        entries = {"report_to_parent": report, **entries}
    result = assemble_step(entries, inputs)
    definitions = result.definitions

    deferred_pools = getattr(journal, "deferred_pools", None)
    if deferred_pools is None:
        deferred_pools = {}
        journal.deferred_pools = deferred_pools
    deferred_pools[path] = dict(result.deferred_pool)

    deferred_universes = getattr(journal, "deferred_universes", None)
    if deferred_universes is None:
        deferred_universes = {}
        journal.deferred_universes = deferred_universes
    deferred_universes[path] = dict(result.deferred_universe)

    assembly_stats = getattr(journal, "tool_assembly_stats", None)
    if assembly_stats is None:
        assembly_stats = {}
        journal.tool_assembly_stats = assembly_stats
    assembly_stats[path] = {
        "exposed_count": result.trace.exposed_count,
        "declaration_bytes": result.trace.declaration_bytes,
    }

    deferred_hints = getattr(journal, "deferred_catalog_hints", None)
    if deferred_hints is None:
        deferred_hints = {}
        journal.deferred_catalog_hints = deferred_hints
    deferred_hints[path] = (
        frozen.get("deferred_catalog_hint")
        if "deferred_catalog_hint" in frozen
        else build_deferred_catalog_hint(result.deferred_universe.values())
    )

    trace = asdict(result.trace)
    trace["exposed"] = [
        {
            **item,
            "label": display_label_for_entry(entries[item["name"]])
            if item["name"] in entries
            else item["name"],
        }
        for item in trace["exposed"]
    ]
    trace["deferred"] = [
        display_label_for_entry(result.deferred_pool[name])
        if name in result.deferred_pool
        else name
        for name in trace["deferred"][:20]
    ]
    trace["excluded"] = [{"name": name, "reason": reason} for name, reason in trace["excluded"]]
    return draft.model_copy(update={"tools": definitions}), trace


async def execute_tool_search(journal, memory_state: dict[str, list[str]], parsed, context):
    """Execute `tool_search` against the authorized deferred pool and persist activations."""
    import asyncio

    started = perf_counter()
    path = execution_path.get()
    if path.startswith("root/model:"):
        path = "root"

    deferred_universe: dict[str, RegisteredTool] = {}
    deferred_pool: dict[str, RegisteredTool] = {}
    exposed_count = 0
    current_bytes = 2
    if journal is not None:
        deferred_universe = dict((getattr(journal, "deferred_universes", None) or {}).get(path, {}))
        deferred_pool = dict((getattr(journal, "deferred_pools", None) or {}).get(path, {}))
        stats = (getattr(journal, "tool_assembly_stats", None) or {}).get(path, {})
        exposed_count = int(stats.get("exposed_count", 0))
        current_bytes = int(stats.get("declaration_bytes", 2))
    if not deferred_universe and not deferred_pool:
        # Fallback for standalone RunService unit tests without Context Runtime assembly
        effective_mcp, _, loading_modes = (
            _effective_mcp_ids(journal)
            if journal
            else (
                frozenset(),
                frozenset(),
                {},
            )
        )
        entries = getattr(journal, "tool_entries", {}) if journal else {}
        mcp_entries = [
            e
            for e in entries.values()
            if (not effective_mcp or getattr(e, "mcp_server_id", None) in effective_mcp)
            and e.name.startswith("mcp_")
        ]
        _, deferred_universe = partition_mcp_tools(
            mcp_entries,
            mode="always",
            loading_modes=loading_modes,
            eager_limit=6,
            eager_bytes=16384,
        )
        already = set(memory_state.get(path, ()))
        deferred_pool = {k: v for k, v in deferred_universe.items() if k not in already}

    search_space = deferred_universe or deferred_pool
    match_kind = "exact_select" if parsed.query.strip().lower().startswith("select:") else "bm25"
    hits = search_deferred_pool(search_space, parsed.query, max_results=parsed.max_results)
    elapsed_ms = max(1, round((perf_counter() - started) * 1000))

    if not hits:
        servers = summarize_available_servers(deferred_pool or search_space)
        return ExecutionReceipt(
            context.call_id,
            "empty",
            "confirmed",
            payload={
                "status": "no_match",
                "query": parsed.query,
                "matchKind": match_kind,
                "elapsedMs": elapsed_ms,
                "matches": [],
                "availableServers": servers,
                "nextAction": (
                    "未在延迟工具池中匹配到工具。请参考 availableServers 中的服务名与示例工具，"
                    "更换业务关键词或使用 select:工具短名 重试。"
                ),
            },
        )

    def _persist_activations(candidates: list[str]) -> tuple[list[str], list[str], int, int]:
        if journal is not None and getattr(journal, "store", None) is not None:
            with journal.store.transaction() as tx:
                _, run = journal.store.lock(tx, journal.run_id)
                journal.store.require_epoch(run, journal.epoch)
                existing = list(read_discovered_tools(journal, tx, path))
                merged, rejected, rem_slots, rem_bytes = _admit_within_budget(
                    existing, candidates, search_space, exposed_count, current_bytes
                )
                upsert_private(
                    journal.store,
                    tx,
                    run,
                    f"tools/v3/discovered/{path}",
                    {"names": merged},
                    [],
                )
                mem = getattr(journal, "discovered_tools_by_path", None)
                if mem is None:
                    mem = {}
                    journal.discovered_tools_by_path = mem
                mem[path] = list(merged)
                return merged, rejected, rem_slots, rem_bytes
        existing = list(memory_state.get(path, ()))
        merged, rejected, rem_slots, rem_bytes = _admit_within_budget(
            existing, candidates, search_space, exposed_count, current_bytes
        )
        memory_state[path] = list(merged)
        if journal is not None:
            mem = getattr(journal, "discovered_tools_by_path", None)
            if mem is None:
                mem = {}
                journal.discovered_tools_by_path = mem
            mem[path] = list(merged)
        return merged, rejected, rem_slots, rem_bytes

    merged_names, budget_rejected, rem_slots, rem_bytes = await asyncio.to_thread(
        _persist_activations, [h.name for h in hits]
    )
    merged_set = set(merged_names)
    rejected_set = set(budget_rejected)

    references = []
    for hit in hits:
        item_status = (
            "activated"
            if hit.name in merged_set
            else "budget_exceeded"
            if hit.name in rejected_set
            else "unavailable"
        )
        entry = search_space.get(hit.name)
        remote_name, server_name, clean_desc, _ = (
            extract_tool_display_meta(entry)
            if entry is not None
            else (hit.remote_name, hit.server_name, hit.summary, "")
        )
        references.append(
            {
                "type": "tool_reference",
                "toolName": hit.name,
                "remoteName": remote_name,
                "serverName": server_name,
                "summary": clean_desc[:180],
                "matchKind": hit.match_kind,
                "score": hit.score,
                "status": item_status,
            }
        )

    activated_any = any(ref["status"] == "activated" for ref in references)
    overall_status = (
        "budget_exceeded"
        if not activated_any and budget_rejected
        else "budget_partial"
        if budget_rejected
        else "activated"
    )
    payload: dict[str, object] = {
        "status": overall_status,
        "query": parsed.query,
        "matchKind": match_kind,
        "elapsedMs": elapsed_ms,
        "activatedCount": sum(1 for ref in references if ref["status"] == "activated"),
        "remainingSlots": rem_slots,
        "remainingBytes": rem_bytes,
        "matches": references,
    }
    if budget_rejected:
        payload["nextAction"] = (
            "单步 32 工具槽位或 64 KiB 声明预算已满，部分候选未能激活。"
            "请优先调用已激活的 toolName，或通过 sub_agent 分担子任务。"
        )
    else:
        payload["nextAction"] = (
            "工具契约已激活并追加至下一轮工具列表末尾，下一轮请直接按 toolName 发起工具调用。"
        )
    return ExecutionReceipt(context.call_id, "ok", "confirmed", payload=payload)


def _admit_within_budget(
    existing: list[str],
    candidates: list[str],
    universe: dict[str, RegisteredTool],
    exposed_count: int,
    current_bytes: int,
) -> tuple[list[str], list[str], int, int]:
    merged = list(dict.fromkeys(existing))
    rejected: list[str] = []
    used_slots = exposed_count
    used_bytes = current_bytes
    for name in candidates:
        if name in merged:
            continue
        entry = universe.get(name)
        if entry is None or entry.definition is None:
            continue
        extra_bytes = len(json_bytes(entry.definition.model_dump())) + 1
        if (
            used_slots + 1 <= TOOL_CATALOG_LIMIT
            and used_bytes + extra_bytes <= TOOL_DECLARATION_BYTES_LIMIT
        ):
            merged.append(name)
            used_slots += 1
            used_bytes += extra_bytes
        else:
            rejected.append(name)
    return (
        merged,
        rejected,
        max(0, TOOL_CATALOG_LIMIT - used_slots),
        max(0, TOOL_DECLARATION_BYTES_LIMIT - used_bytes),
    )
