"""版本化上下文组合策略、业务 Skill 依赖与范围扩展配置。

设计原则（见 TECH_DESIGN.md §2.2 与 §3.2）：
- ``resolve_profile()`` 与 ``enumerate_usages()`` 共用同一份静态规则定义，保证
  PromptOps 页面的“使用位置”与 Runtime 实际装配路径完全同源；
- 租户与工作空间扩展按可信 UUID 精确匹配（解析 ``COMPASS_CONTEXT_SCOPE_PROFILES``），
  仅允许声明的 ``output_template`` 插槽替换输出模板，其余扩展只能追加；
- 业务 Skill 显式声明所需工具、适用阶段与权限门控，缺任一工具或授权即被剔除。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from compass_agent.context_runtime.contracts import ContextPhase, DeliverableType, TaskType
from compass_agent.promptops.catalog import UsageEntry, register_runtime_usages
from compass_agent.promptops.layout import POLICY_VERSION
from compass_agent.promptops.paths import normalize_path

SUPPORTED_POLICY_VERSIONS = frozenset({POLICY_VERSION})


@dataclass(frozen=True, slots=True)
class SkillSpec:
    """受管业务 Skill 规格：附加指令片段 + 依赖工具/授权门控。"""

    key: str
    logical_path: str
    label: str
    required_tools: tuple[str, ...]
    phases: tuple[ContextPhase, ...]
    required_grants: tuple[str, ...] = ("analysis",)
    tasks: tuple[TaskType, ...] = ("business_qa", "data_analysis", "dashboard", "business_report")


# 首批受管业务 Skill：指标口径核对（依赖数据库工具）与报告结构组织
SKILL_SPECS: tuple[SkillSpec, ...] = (
    SkillSpec(
        key="metric-check",
        logical_path="shared/skills/metric-check.md",
        label="业务 Skill · 指标口径核对",
        required_tools=("database_query",),
        phases=("query", "analyze"),
        required_grants=("analysis",),
        tasks=("business_qa", "data_analysis", "dashboard", "business_report"),
    ),
    SkillSpec(
        key="report-outline",
        logical_path="shared/skills/report-outline.md",
        label="业务 Skill · 报告结构组织",
        required_tools=(),
        phases=("plan", "generate"),
        required_grants=("analysis",),
        tasks=("business_report", "dashboard"),
    ),
)

SKILLS_BY_KEY: dict[str, SkillSpec] = {spec.key: spec for spec in SKILL_SPECS}


@dataclass(frozen=True, slots=True)
class ScopeProfileConfig:
    """租户/工作空间级别的可信范围扩展配置（来自 COMPASS_CONTEXT_SCOPE_PROFILES）。"""

    name: str
    tenant_id: UUID | None = None
    workspace_id: UUID | None = None
    audience: str = "经营管理团队"
    default_unit: str = "元"
    # 仅允许覆盖声明的 output_template 插槽（例如财务部门替换周报模板为 finance.md）
    report_template_path: str | None = None
    extra_paths: tuple[str, ...] = ()


DEFAULT_SCOPE_PROFILE = ScopeProfileConfig(name="platform-default")


@dataclass(frozen=True, slots=True)
class Profile:
    """单次逻辑步骤的确定性组合结果。"""

    policy_version: str
    scope_profile: str
    task: TaskType
    scene: str
    phase: ContextPhase
    deliverable: DeliverableType
    logical_paths: tuple[str, ...]
    allowed_tools: tuple[str, ...]
    candidate_skills: tuple[SkillSpec, ...]
    required_context_kinds: tuple[str, ...]
    audience: str
    default_unit: str


# 四类任务的通用方法路径
_TASK_SYSTEM_PATHS: dict[TaskType, str] = {
    "business_qa": "tasks/business_qa/system.md",
    "data_analysis": "tasks/data_analysis/system.md",
    "dashboard": "tasks/dashboard/system.md",
    "business_report": "tasks/business_report/system.md",
}

# 四类任务的默认场景交付片段路径
_DEFAULT_SCENE_PATHS: dict[TaskType, str] = {
    "business_qa": "tasks/business_qa/scenes/metric_lookup/answer.md",
    "data_analysis": "tasks/data_analysis/scenes/period_comparison/answer.md",
    "dashboard": "tasks/dashboard/scenes/channel_overview/layout.md",
    "business_report": "tasks/business_report/scenes/weekly/report.md",
}

# 各阶段允许暴露给模型的工具集合上界（identify 绝不开放执行工具；语义治理工具仍由实时权限交集门控）
_PHASE_TOOLS: dict[ContextPhase, tuple[str, ...]] = {
    "identify": (),
    "plan": ("todo_write",),
    "query": (
        "database_query",
        "python_analysis",
        "sub_agent",
        "todo_write",
        "create_workflow",
        "schedule_read",
        "schedule_write",
        "search_documents",
        "read_document",
        "search_semantics",
        "get_metric_definition",
        "resolve_semantics",
        "query_metric",
        "discover_semantic_candidates",
        "review_semantic_change",
        "submit_semantic_change",
    ),
    "analyze": (
        "database_query",
        "python_analysis",
        "sub_agent",
        "todo_write",
        "create_workflow",
        "search_documents",
        "read_document",
        "search_semantics",
        "get_metric_definition",
        "resolve_semantics",
        "query_metric",
        "discover_semantic_candidates",
    ),
    "generate": ("todo_write", "create_workflow"),
}

# 各阶段必需上下文类型（用于装配完整性与必要材料保留率统计）
_PHASE_REQUIRED_KINDS: dict[ContextPhase, tuple[str, ...]] = {
    "identify": ("system", "question"),
    "plan": ("system", "question"),
    "query": ("system", "question"),
    "analyze": ("system", "question", "observation"),
    "generate": ("system", "question"),
}

# 允许作为 report_template_path 替换槽的受控路径白名单
ALLOWED_REPORT_TEMPLATE_SLOTS = frozenset(
    {
        "tasks/business_report/scenes/weekly/report.md",
        "tasks/business_report/scenes/weekly/finance.md",
    }
)


def parse_scope_profiles(raw: str | None) -> tuple[ScopeProfileConfig, ...]:
    """解析 COMPASS_CONTEXT_SCOPE_PROFILES 环境变量，校验 UUID 与插槽冲突。"""
    text = (raw or "").strip()
    if not text or text in {"{}", "[]"}:
        return ()
    parsed = json.loads(text)
    entries: list[dict[str, Any]]
    if isinstance(parsed, list):
        entries = parsed
    elif isinstance(parsed, dict):
        raw_list = parsed.get("profiles")
        if isinstance(raw_list, list):
            entries = raw_list
        else:
            # 支持 {"tenantId:workspaceId": {...}} 简写字典格式
            entries = []
            for key, val in parsed.items():
                if not isinstance(val, dict):
                    raise ValueError(f"无效的 scope profile 项：{key}")
                item = dict(val)
                if ":" in key and "tenantId" not in item:
                    t_part, w_part = key.split(":", 1)
                    item["tenantId"] = t_part
                    if w_part and w_part != "*":
                        item["workspaceId"] = w_part
                item.setdefault("name", key)
                entries.append(item)
    else:
        raise ValueError("COMPASS_CONTEXT_SCOPE_PROFILES 必须为 JSON 对象或数组")

    seen_keys: set[tuple[UUID | None, UUID | None]] = set()
    configs: list[ScopeProfileConfig] = []
    for item in entries:
        if not isinstance(item, dict):
            raise ValueError("scope profile 条目必须为 JSON 对象")
        tenant_id = UUID(str(item["tenantId"])) if item.get("tenantId") else None
        workspace_id = UUID(str(item["workspaceId"])) if item.get("workspaceId") else None
        if workspace_id is not None and tenant_id is None:
            raise ValueError("指定 workspaceId 时必须同时指定 tenantId")
        pair = (tenant_id, workspace_id)
        if pair in seen_keys:
            raise ValueError(f"检测到重复的 scope profile 绑定：{pair}")
        seen_keys.add(pair)

        report_tpl = item.get("reportTemplatePath")
        if report_tpl is not None:
            report_tpl = normalize_path(str(report_tpl))
            if report_tpl not in ALLOWED_REPORT_TEMPLATE_SLOTS:
                raise ValueError(f"报告模板替换槽路径不在白名单中：{report_tpl}")

        extra_raw = item.get("extraPaths") or ()
        extra_paths = tuple(normalize_path(str(p)) for p in extra_raw)
        configs.append(
            ScopeProfileConfig(
                name=str(item.get("name") or f"scope-{len(configs) + 1}"),
                tenant_id=tenant_id,
                workspace_id=workspace_id,
                audience=str(item.get("audience") or DEFAULT_SCOPE_PROFILE.audience),
                default_unit=str(item.get("defaultUnit") or DEFAULT_SCOPE_PROFILE.default_unit),
                report_template_path=report_tpl,
                extra_paths=extra_paths,
            )
        )
    return tuple(configs)


def match_scope_profile(
    tenant_id: UUID | None,
    workspace_id: UUID | None,
    profiles: tuple[ScopeProfileConfig, ...] = (),
) -> ScopeProfileConfig:
    """按最具体规则匹配可信 (tenant_id, workspace_id)，未命中时回退平台默认。"""
    if tenant_id is not None and workspace_id is not None:
        for cfg in profiles:
            if cfg.tenant_id == tenant_id and cfg.workspace_id == workspace_id:
                return cfg
    if tenant_id is not None:
        for cfg in profiles:
            if cfg.tenant_id == tenant_id and cfg.workspace_id is None:
                return cfg
    for cfg in profiles:
        if cfg.tenant_id is None and cfg.workspace_id is None:
            return cfg
    return DEFAULT_SCOPE_PROFILE


def resolve_profile(
    scope: tuple[UUID | None, UUID | None],
    task: TaskType,
    scene: str,
    phase: ContextPhase,
    policy_version: str = POLICY_VERSION,
    *,
    scope_profiles: tuple[ScopeProfileConfig, ...] = (),
    deliverable: DeliverableType | None = None,
) -> Profile:
    """按策略版本、可信范围、任务、场景与执行阶段计算唯一有序的上下文剖面。"""
    if policy_version not in SUPPORTED_POLICY_VERSIONS:
        raise ValueError(f"不支持的策略版本：{policy_version}")

    tenant_id, workspace_id = scope
    scope_cfg = match_scope_profile(tenant_id, workspace_id, scope_profiles)
    effective_deliverable: DeliverableType = deliverable or task

    # 系统片段固定组合顺序：通用根指令 -> 任务方法 -> 场景/模板槽 -> 执行阶段 -> 范围追加
    paths: list[str] = [
        "shared/fragments/base.md",
        _TASK_SYSTEM_PATHS[task],
    ]

    # 输出模板槽：仅 business_report 允许由 scope_cfg.report_template_path 替换
    scene_path = _DEFAULT_SCENE_PATHS[task]
    if task == "business_report" and scope_cfg.report_template_path is not None:
        scene_path = scope_cfg.report_template_path
    paths.append(scene_path)

    # 阶段目标指令（逻辑路径，经 PromptReader.load_logical 映射到 shared/execution.json）
    paths.append(f"shared/stages/{phase}.md")

    # 租户/工作空间附加片段（只追加，不替换核心边界）
    for extra in scope_cfg.extra_paths:
        paths.append(extra)

    # 在需要查询或分析数据工具时附加数据库使用补充指南
    allowed_tools = _PHASE_TOOLS[phase]
    if "database_query" in allowed_tools:
        paths.append("shared/tools/database-query.md")

    # 筛选适用当前任务与阶段的候选业务 Skill（后续仍由 pipeline 按工具与权限做交集过滤）
    candidate_skills = tuple(
        spec for spec in SKILL_SPECS if task in spec.tasks and phase in spec.phases
    )

    # 有序去重
    unique_paths = tuple(dict.fromkeys(paths))
    return Profile(
        policy_version=policy_version,
        scope_profile=scope_cfg.name,
        task=task,
        scene=scene,
        phase=phase,
        deliverable=effective_deliverable,
        logical_paths=unique_paths,
        allowed_tools=allowed_tools,
        candidate_skills=candidate_skills,
        required_context_kinds=_PHASE_REQUIRED_KINDS[phase],
        audience=scope_cfg.audience,
        default_unit=scope_cfg.default_unit,
    )


def enumerate_usages(policy_version: str = POLICY_VERSION) -> tuple[UsageEntry, ...]:
    """从同一份策略规则导出全部静态使用位置，供 PromptOps 使用位置面板与发布校验共用。"""
    if policy_version not in SUPPORTED_POLICY_VERSIONS:
        return ()
    entries: list[UsageEntry] = [
        UsageEntry("shared/fragments/base.md", "context_runtime", "通用根系统提示词", "runtime"),
        UsageEntry(
            "shared/execution.json", "context_runtime", "五阶段与业务 Skill 聚合指令", "runtime"
        ),
        UsageEntry(
            "shared/policies.json",
            "context_runtime",
            "通用约束、轮次上限与结构化输出协议",
            "runtime",
            variables=("tool_limit",),
        ),
        UsageEntry(
            "shared/tool-guidance.json", "context_runtime", "工具补充指南与定时任务指引", "runtime"
        ),
    ]
    for task, path in _TASK_SYSTEM_PATHS.items():
        entries.append(
            UsageEntry(path, f"context_runtime.task.{task}", f"任务通用方法 · {task}", "runtime")
        )
    entries.extend(
        [
            UsageEntry(
                "tasks/business_qa/scenes/metric_lookup/answer.md",
                "context_runtime.scene.business_qa",
                "经营问答 · 指标口径核对",
                "runtime",
            ),
            UsageEntry(
                "tasks/data_analysis/scenes/period_comparison/answer.md",
                "context_runtime.scene.data_analysis",
                "数据分析 · 跨期对比拆解",
                "runtime",
            ),
            UsageEntry(
                "tasks/dashboard/scenes/channel_overview/layout.md",
                "context_runtime.scene.dashboard",
                "看板创建 · 渠道概览布局",
                "runtime",
            ),
            UsageEntry(
                "tasks/business_report/scenes/weekly/report.md",
                "context_runtime.scene.business_report",
                "经营报告 · 通用周报模板",
                "runtime",
                variables=("period", "unit", "audience"),
            ),
            UsageEntry(
                "tasks/business_report/scenes/weekly/finance.md",
                "context_runtime.scene.business_report.finance",
                "经营报告 · 财务周报模板（范围替换槽）",
                "runtime",
                variables=("period", "unit"),
            ),
        ]
    )
    return tuple(entries)


# 启动加载时将动态规则引用注册到 PromptOps 目录，避免反向循环依赖
register_runtime_usages(enumerate_usages)
