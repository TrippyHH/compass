"""确定本步可见能力。输入必须来自宿主已鉴权的绑定，不接受客户端提交的声明。"""

from dataclasses import dataclass

from compass_agent.schemas import ToolDefinition
from compass_agent.tools.contracts import json_bytes

DIRECT = {"SC-33", "SC-37", "SC-39"}
LIGHT = DIRECT | {"SC-01", "SC-08", "SC-16", "SC-21"}
GOVERN = ("discover_semantic_candidates", "review_semantic_change", "submit_semantic_change")


@dataclass(frozen=True, slots=True)
class ToolGovernance:
    channel: str
    pack: str
    effect: str = "read_only"
    approval: str = "none"


# 目录顺序就是前缀顺序，不能依赖集合遍历或连接探测的完成时间。
RULES = {
    name: ToolGovernance(channel, pack, effect, approval)
    for channel, pack, names, effect, approval in (
        (
            "always_on",
            "core_base",
            ("final_answer", "read_tool_result"),
            "read_only",
            "none",
        ),
        (
            "always_on",
            "data_base",
            (
                "search_semantics",
                "get_metric_definition",
                "resolve_semantics",
                "query_metric",
                "database_query",
            ),
            "read_only",
            "none",
        ),
        ("always_on", "subagent_base", ("report_to_parent",), "read_only", "none"),
        ("always_on", "doc_base", ("search_documents", "read_document"), "read_only", "none"),
        ("always_on", "memory_base", ("memory_save", "memory_forget"), "local_artifact", "none"),
        ("scene_routed", "memory_recall", ("memory_search", "memory_get"), "read_only", "none"),
        ("always_on", "schedule_base", ("schedule_read",), "read_only", "none"),
        ("always_on", "schedule_base", ("schedule_write",), "external_write", "required"),
        ("user_selected", "long_task", ("goal",), "read_only", "conditional"),
        ("user_selected", "workflow_pack", ("create_workflow",), "read_only", "conditional"),
        (
            "user_selected",
            "semantic_govern",
            ("discover_semantic_candidates",),
            "local_effect",
            "conditional",
        ),
        ("user_selected", "semantic_govern", ("review_semantic_change",), "read_only", "none"),
        (
            "user_selected",
            "semantic_govern",
            ("submit_semantic_change",),
            "local_effect",
            "required",
        ),
        ("scene_routed", "deep_analysis_pack", ("todo_write",), "read_only", "none"),
        ("scene_routed", "deep_analysis_pack", ("python_analysis",), "local_artifact", "none"),
        ("scene_routed", "deep_analysis_pack", ("sub_agent",), "read_only", "none"),
    )
    for name in names
}


@dataclass(frozen=True, slots=True)
class ToolAssemblyResult:
    definitions: list[ToolDefinition]
    authorized_pool: tuple[str, ...]
    deferred_pool: tuple[str, ...]
    trace: dict


class ToolAssembler:
    def assemble(
        self,
        definitions,
        *,
        scene,
        phase="work",
        selection=None,
        maintainer=False,
        scheduled=False,
        child=False,
        flags=None,
        assets=None,
        permission_count=0,
        defaults=(),
        plugin_pool=None,
        skills=None,
    ):
        selection, flags, assets = selection or {}, flags or {}, assets or {}
        packs = set(selection.get("packs", ()))
        requested = {
            "workflow_": set(selection.get("workflowIds", ())),
            "mcp_": set(selection.get("mcpServerIds") or defaults),
        }
        if scene in ("SC-29", "SC-30"):
            packs.add("workflow_pack")
        if scene in ("SC-36", "SC-38") or flags.get("has_semantic_draft"):
            packs.add("semantic_govern")
        if scene == "SC-40" or flags.get("has_active_goal"):
            packs.add("long_task")
        pool = {}
        excluded = []
        for definition in definitions:
            name = definition.function.name
            if name in GOVERN and not maintainer:
                permission_count += 1
                continue
            # 子任务的输入已经是父级可见集，未知插件不能被推定为只读。
            if (
                (
                    child
                    and (
                        name not in RULES
                        or RULES[name].effect != "read_only"
                        or RULES[name].channel != "always_on"
                        or name == "final_answer"
                    )
                )
                or (not child and name == "report_to_parent")
                or (scheduled and name.startswith("memory_"))
                or (scheduled and name in (*GOVERN, "schedule_write", "create_workflow", "goal"))
            ):
                excluded.append({"name": name, "reason": "role"})
                continue
            pool[name] = definition
        order = [n for n in RULES if n in pool] + sorted(pool.keys() - RULES.keys())
        buckets: dict[str, list] = {"always_on": [], "user_selected": [], "scene_routed": []}
        active = (
            plugin_pool
            and "tool_search" in pool
            and phase not in {"identify", "verify", "answer_stream", "delivery_only"}
        )
        for name in order:
            if active and plugin_pool and name in plugin_pool.items:
                continue
            rule = (
                ToolGovernance("always_on", name)
                if name in {"load_skill", "tool_search"}
                else RULES.get(name)
            )
            reason = "scene"
            channel = rule.channel if rule else "user_selected"
            pack = rule.pack if rule else "user_extension"
            selected = channel == "always_on"
            if phase in {"identify", "verify", "answer_stream", "delivery_only"}:
                selected = phase == "delivery_only" and name == "final_answer"
                reason = "stage"
            elif name == "python_analysis" and "python_sandbox" in packs:
                selected, channel, pack = True, "user_selected", "python_sandbox"
            elif not rule:
                selected = any(
                    name.startswith(prefix) and str(assets.get(name)) in ids
                    for prefix, ids in requested.items()
                )
            elif channel == "user_selected":
                selected = pack in packs
            elif channel == "scene_routed":
                selected = scene not in LIGHT and scene not in {
                    "SC-29",
                    "SC-30",
                    "SC-34",
                    "SC-36",
                    "SC-38",
                }
                if name in {"memory_search", "memory_get"}:
                    selected = selected or bool(flags.get("memory_recall"))
                if name == "todo_write":
                    selected = (
                        scene not in LIGHT
                        or flags.get("requires_plan")
                        or flags.get("has_active_plan")
                    )
                if name == "python_analysis" and scene == "SC-34":
                    selected = True
            if selected:
                buckets[channel].append((name, pack))
            elif rule or reason == "stage":
                excluded.append({"name": name, "reason": reason})
        if active and plugin_pool:
            buckets["tool_search_activated"] = [
                (n, "mcp") for n in plugin_pool.activated if n in pool
            ]
        if skills and "load_skill" in pool and phase == "work":
            # 两种延迟能力按首次可见的先后追加，避免交错调用时改变已有工具前缀。
            already = {n for group in buckets.values() for n, _ in group}
            extra = [n for n in skills.unlocked if n in pool and n not in already]
            excluded = [e for e in excluded if e["name"] not in extra]
            buckets["skill_activated"] = [(n, "skill_recommended") for n in extra]
        visible = []
        exposed = []
        size = 2
        extension_count = 0
        ordered = [(c, n, p) for c, group in buckets.items() for n, p in group]
        if skills and skills.order:
            positions = {n: i for i, n in enumerate(skills.order)}
            ordered.sort(key=lambda e: positions.get(e[1], len(positions)))
        for channel, name, pack in ordered:
            # 分别计算声明与分隔符，避免每加入一项就重新编码全部前缀。
            delta = len(json_bytes(pool[name].model_dump())) + bool(visible)
            if (
                len(visible) >= 32
                or size + delta > 65536
                or (pack == "user_extension" and extension_count >= 12)
            ):
                excluded.append({"name": name, "reason": "budget"})
                continue
            extension_count += int(pack == "user_extension")
            size += delta
            visible.append(pool[name])
            exposed.append(dict(name=name, label=name, channel=channel, pack=pack))
        if skills and phase == "work":
            skills.order = [e["name"] for e in exposed]
        loaded = {e["name"] for e in exposed}
        deferred = tuple(n for n in order if n not in loaded)
        reasons = {e["name"] for e in excluded}
        unselected = [n for n in deferred if n not in reasons]
        if plugin_pool and not plugin_pool.items:
            excluded.append({"name": "tool_search", "reason": "no_deferred_tools"})
        trace = dict(
            authorized_count=len(pool),
            exposed_count=len(visible),
            deferred_count=len(unselected),
            excluded_count=len(excluded),
            permission_filtered_count=permission_count,
            declaration_bytes=size,
            declaration_tokens=(size + 3) // 4,
            exposed=exposed,
            deferred=unselected[:20],
            excluded=sorted(excluded, key=lambda x: x["name"]),
        )
        if plugin_pool:
            trace["tool_search_mode"] = plugin_pool.mode
            for item in exposed:
                item["label"] = plugin_pool.labels.get(item["name"], item["name"])
            if active:
                plugin_pool.trace(visible, trace)
        return ToolAssemblyResult(visible, tuple(order), deferred, trace)
