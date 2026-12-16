"""PromptOps 资产目录、用途登记、变量白名单与随包枚举。

职责边界（见 PROMPTOPS_TECH_DESIGN.md §2 与 ASSET_MODEL_UPDATE.md）：
- 统一登记非 Run 消费点、公开启动卡片白名单与变量规格
  （`period`、`unit`、`audience`、`tool_limit`、`workflow_name`）；
- 通过 `importlib.resources` 只读枚举 `compass_agent.prompts` 包内常规文件
  （跳过软链接与 `legacy_layout.json`）；
- 以代码 `tools/catalog.py` 为工具参数 Schema 的唯一真源，提供 `bundled()` 与
  `validate_asset()` 供导入、预览、发布与同步复用。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from compass_agent.promptops.layout import POLICY_VERSION, layout_fingerprint
from compass_agent.promptops.paths import canonical_hash, normalize_path, sha256_text, validate_body
from compass_agent.promptops.structured import (
    build_tool_asset_from_definition,
    merge_schema_descriptions,
    validate_grouped_json,
    validate_scenes,
    validate_tool,
)
from compass_agent.promptops.template import (
    TemplateIssue,
    VariableSpec,
    validate_template_variables,
)
from compass_agent.schemas import ToolDefinition
from compass_agent.tools.catalog import TOOLS
from compass_agent.tools.catalog_contracts import CatalogContext

# 全局允许的变量白名单与默认样例（遵循 docs/prompt-format.md）
VARIABLES: dict[str, VariableSpec] = {
    "period": VariableSpec(
        name="period",
        value_type="string",
        required=True,
        default="本周",
        max_length=80,
        description="报告覆盖期间，由问题中的日期或 Run 受理日期解析",
        sample="2025-11-17 至 2025-11-23",
    ),
    "unit": VariableSpec(
        name="unit",
        value_type="string",
        required=True,
        default="元",
        max_length=32,
        description="指标计量单位，缺省使用已核实口径单位",
        sample="元",
    ),
    "audience": VariableSpec(
        name="audience",
        value_type="string",
        required=True,
        default="经营管理团队",
        max_length=80,
        description="报告目标读者，来自租户/工作区 scopeProfiles 配置",
        sample="经营总部管理层",
    ),
    "tool_limit": VariableSpec(
        name="tool_limit",
        value_type="integer",
        required=True,
        default="12",
        max_length=16,
        description="单轮工具调用预算上限（正整数字符串）",
        sample="12",
    ),
    "workflow_name": VariableSpec(
        name="workflow_name",
        value_type="string",
        required=True,
        default="渠道实付对比",
        max_length=120,
        description="所选已保存动态工作流的名称",
        sample="两周渠道实付对比",
    ),
}

# 自由新建未接入文件允许试填的公开样例变量集
PUBLIC_SAMPLE_VARIABLES: dict[str, VariableSpec] = {
    name: VARIABLES[name] for name in ("period", "unit", "audience")
}


@dataclass(frozen=True)
class UsageEntry:
    """提示词资产的静态消费位置声明，供 PromptOps「使用位置」展示与发布前强校验。"""

    path: str
    consumer: str
    label: str
    kind: str  # "runtime" | "routing" | "tool" | "starter" | "support"
    variables: tuple[str, ...] = ()
    required: bool = True


@dataclass(frozen=True)
class BundledFile:
    """随包出厂提示词文件元数据与正文。"""

    path: str
    body: str
    sha256: str
    byte_count: int
    title: str


# 允许由 Context Runtime 注册动态剖面消费点（避免 promptops 反向依赖 context_runtime）
_RUNTIME_USAGE_PROVIDER: Callable[[str], tuple[UsageEntry, ...]] | None = None


def register_runtime_usages(provider: Callable[[str], tuple[UsageEntry, ...]]) -> None:
    """由 context_runtime 模块在加载时注册动态组合规则的静态消费位置提供者。"""
    global _RUNTIME_USAGE_PROVIDER
    _RUNTIME_USAGE_PROVIDER = provider


def code_tool_definitions() -> dict[str, ToolDefinition]:
    """提取当前代码注册表中全部内建与业务工具的权威 ToolDefinition。"""
    ctx = CatalogContext(
        enabled=frozenset(spec.capability for spec in TOOLS),
        database=True,
        sandbox=True,
        workflow=True,
        semantic_read=True,
        semantic_query=True,
        semantic_propose=True,
        semantic_govern=True,
    )
    result: dict[str, ToolDefinition] = {}
    for spec in TOOLS:
        definition = spec.definition(ctx)
        if definition is not None:
            result[spec.name] = definition
    return result


def code_scenes() -> list[dict[str, Any]]:
    """读取代码权威的 40 场景固定路由属性目录（routing/scenes.json）。"""
    scenes_file = resources.files("compass_agent.routing").joinpath("scenes.json")
    raw = json.loads(scenes_file.read_text(encoding="utf-8"))
    return list(raw.get("scenes", []))


def default_tool_examples() -> dict[str, list[dict[str, Any]]]:
    """为内建工具提供符合代码 Schema 的出厂示例（可由管理员在线修改）。"""
    return {
        "database_query": [
            {
                "description": "发现当前工作区可用数据连接",
                "arguments": {"op": "list_connections"},
            },
            {
                "description": "列出可查询的数据表",
                "arguments": {"op": "list_tables", "offset": 0},
            },
        ],
        "todo_write": [
            {
                "description": "初始化任务步骤清单",
                "arguments": {
                    "op": "replace",
                    "baseVersion": 0,
                    "items": [{"id": "t1", "goal": "核对数据表结构并执行查询"}],
                },
            }
        ],
        "sub_agent": [
            {
                "description": "委派只读分析子任务",
                "arguments": {
                    "prompt": (
                        "查询 2025-11-17 至 2025-11-23 各渠道实付金额汇总（单位：分）"
                        "并返回前 5 渠道。"
                    )
                },
            }
        ],
        "search_documents": [
            {
                "description": "搜索企业制度的有效条款",
                "arguments": {"query": "报销标准", "kind": "knowledge"},
            }
        ],
        "read_document": [
            {
                "description": "使用本轮检索签发的引用回读原文",
                "arguments": {"ref": "00000000-0000-5000-8000-000000000001", "offset": 0},
            }
        ],
        "search_semantics": [
            {
                "description": "按关键词检索可见的销售额相关指标与术语",
                "arguments": {"query": "销售额", "kinds": ["metric", "term"], "limit": 12},
            }
        ],
        "get_metric_definition": [
            {
                "description": "读取指定语义资产的完整公式与关联实体",
                "arguments": {"asset_id": "00000000-0000-4000-8000-000000000001"},
            }
        ],
        "resolve_semantics": [
            {
                "description": "解析带期间与分组维度的指标称谓并签发 query_ref",
                "arguments": {
                    "mention": "支付 GMV",
                    "parameters": {
                        "start": "2025-11-17",
                        "end": "2025-11-24",
                        "group_by": "channel",
                    },
                },
            }
        ],
        "query_metric": [
            {
                "description": "使用已签发的 query_ref 执行双期同比或环比对比",
                "arguments": {
                    "query_ref": "00000000-0000-4000-8000-000000000002",
                    "operation": "compare",
                    "comparison": {"start": "2025-11-10", "end": "2025-11-17"},
                },
            }
        ],
        "discover_semantic_candidates": [
            {
                "description": "在开放查询完成后提名具备复用价值的指标保存建议",
                "arguments": {
                    "trigger": "suggest",
                    "reuse_reason": "每周经营例会复核渠道首报与终报差异时均需使用",
                    "fields": {
                        "name": "渠道首报终报差额",
                        "domain": "sales",
                        "unit": "cny_cent",
                        "summary": "同一周期最新报送实付额减去首次报送实付额",
                        "formula": "SUM(latest_paid_cent) - SUM(first_paid_cent)",
                    },
                },
            }
        ],
        "review_semantic_change": [
            {
                "description": "送审前审查指标草稿的校验发现与反向依赖影响",
                "arguments": {"version_id": "00000000-0000-4000-8000-000000000003"},
            }
        ],
        "submit_semantic_change": [
            {
                "description": "在维护者明确要求时提交已审查草稿进入两级人工审批",
                "arguments": {
                    "version_id": "00000000-0000-4000-8000-000000000003",
                    "expected_digest": "0" * 64,
                    "note": "完成净 ROAS 扣减渠道返点口径修订，申请业务与数据审批",
                    "request_key": "submit-net-roas-v2",
                },
            }
        ],
    }


def static_usages() -> tuple[UsageEntry, ...]:
    """返回全部内建非 Run 消费点与核心资产引用清单。"""
    entries: list[UsageEntry] = [
        UsageEntry("shared/fragments/base.md", "context_runtime", "通用根系统提示词", "runtime"),
        UsageEntry(
            "shared/execution.json", "context_runtime", "阶段目标与业务 Skill 指令集", "runtime"
        ),
        UsageEntry(
            "shared/policies.json",
            "context_runtime",
            "通用约束与结构化输出协议",
            "runtime",
            variables=("tool_limit",),
        ),
        UsageEntry("shared/tool-guidance.json", "context_runtime", "工具使用补充指南", "runtime"),
        UsageEntry("support/routing/scenes.json", "routing", "40 场景意图识别目录", "routing"),
        UsageEntry(
            "support/routing/instructions.json", "routing", "意图分类与分流引导指令", "routing"
        ),
        UsageEntry(
            "support/delivery/repair.md", "context_runtime", "结构化交付单次修正指令", "support"
        ),
        UsageEntry(
            "support/diagnostics/reliability-request.md",
            "reliability",
            "可靠性模拟诊断固定题面",
            "support",
        ),
        UsageEntry(
            "support/session/title.md", "session_title", "会话自动标题生成提示词", "support"
        ),
        UsageEntry(
            "support/subagent/analysis.md", "subagent", "隔离分析子 Agent 系统提示词", "support"
        ),
        UsageEntry(
            "support/starters/analysis.json",
            "starters.chat",
            "分析页课程与通用启动卡片",
            "starter",
            variables=("workflow_name",),
        ),
        UsageEntry(
            "support/starters/semantic-analysis.json",
            "starters.chat",
            "第 22 课 · 语义治理课堂启动卡片",
            "starter",
        ),
        UsageEntry(
            "support/starters/models/intent-routing.json",
            "starters.test",
            "模型测试 · 意图分流示例",
            "starter",
        ),
        UsageEntry(
            "support/starters/models/escalation.json",
            "starters.test",
            "模型测试 · 升级判断示例",
            "starter",
        ),
        UsageEntry(
            "support/starters/models/severity.json",
            "starters.test",
            "模型测试 · 严重度评分示例",
            "starter",
        ),
        UsageEntry(
            "support/starters/models/multi-question.json",
            "starters.test",
            "模型测试 · 综合决策多问题示例",
            "starter",
        ),
        UsageEntry(
            "support/starters/models/generation-defaults.json",
            "starters.test",
            "模型测试 · 生成模型默认示例",
            "starter",
        ),
        UsageEntry("tasks/business_qa/system.md", "context_runtime", "任务 · 经营问答", "runtime"),
        UsageEntry(
            "tasks/business_qa/scenes/metric_lookup/answer.md",
            "context_runtime",
            "场景 · 指标口径核对",
            "runtime",
        ),
        UsageEntry(
            "tasks/data_analysis/system.md", "context_runtime", "任务 · 数据分析", "runtime"
        ),
        UsageEntry(
            "tasks/data_analysis/scenes/period_comparison/answer.md",
            "context_runtime",
            "场景 · 跨期对比拆解",
            "runtime",
        ),
        UsageEntry("tasks/dashboard/system.md", "context_runtime", "任务 · 看板创建", "runtime"),
        UsageEntry(
            "tasks/dashboard/scenes/channel_overview/layout.md",
            "context_runtime",
            "场景 · 渠道概览看板",
            "runtime",
        ),
        UsageEntry(
            "tasks/business_report/system.md", "context_runtime", "任务 · 经营报告", "runtime"
        ),
        UsageEntry(
            "tasks/business_report/scenes/weekly/report.md",
            "context_runtime",
            "场景 · 经营周报模板",
            "runtime",
            variables=("period", "unit", "audience"),
        ),
        UsageEntry(
            "tasks/business_report/scenes/weekly/finance.md",
            "context_runtime",
            "场景 · 财务周报模板",
            "runtime",
            variables=("period", "unit"),
        ),
    ]
    for tool_name in sorted(code_tool_definitions()):
        entries.append(
            UsageEntry(
                f"tools/{tool_name}.json",
                f"tool.{tool_name}",
                f"工具声明 · {tool_name}",
                "tool",
            )
        )
    return tuple(entries)


def registered_usages(policy_version: str = POLICY_VERSION) -> tuple[UsageEntry, ...]:
    """合并静态消费点与 Context Runtime 注册的动态规则引用，并去重。"""
    combined = list(static_usages())
    if _RUNTIME_USAGE_PROVIDER is not None:
        seen = {(item.path, item.consumer, item.label) for item in combined}
        for item in _RUNTIME_USAGE_PROVIDER(policy_version):
            key = (item.path, item.consumer, item.label)
            if key not in seen:
                combined.append(item)
                seen.add(key)
    return tuple(combined)


def usages_for_path(path: str, policy_version: str = POLICY_VERSION) -> tuple[UsageEntry, ...]:
    """返回指定路径对应的全部消费位置（空元组表示“尚未接入”）。"""
    return tuple(item for item in registered_usages(policy_version) if item.path == path)


def allowed_variables_for_path(
    path: str,
    policy_version: str = POLICY_VERSION,
) -> dict[str, VariableSpec]:
    """计算指定路径允许使用的变量集合。

    规则：共享路径仅允许**所有**消费方共同提供的变量交集；未接入的自由文件允许公开样例变量。
    """
    usages = usages_for_path(path, policy_version)
    if not usages:
        return dict(PUBLIC_SAMPLE_VARIABLES)
    # 同一资产被多处引用时，只允许所有调用点都提供的变量交集
    common: set[str] | None = None
    for usage in usages:
        vars_set = set(usage.variables)
        common = vars_set if common is None else common.intersection(vars_set)
    return {name: VARIABLES[name] for name in sorted(common or ()) if name in VARIABLES}


def required_paths(policy_version: str = POLICY_VERSION) -> frozenset[str]:
    """返回当前策略版本运行所必需的全部资产路径集合。"""
    return frozenset(item.path for item in registered_usages(policy_version) if item.required)


def current_policy_digest(policy_version: str = POLICY_VERSION) -> str:
    """计算当前代码策略版本、必需路径、变量声明与场景固定属性的确定性指纹。"""
    usages = registered_usages(policy_version)
    fixed_scenes = [
        {
            "scene_id": s["scene_id"],
            "category_id": s["category_id"],
            "task_type": s["task_type"],
            "difficulty": s["difficulty"],
            "response_mode": s["response_mode"],
            "required_capabilities": s.get("required_capabilities", []),
        }
        for s in code_scenes()
    ]
    tool_schemas = {
        name: definition.function.parameters
        for name, definition in sorted(code_tool_definitions().items())
    }
    return layout_fingerprint(
        {
            "usages": [
                {
                    "path": u.path,
                    "consumer": u.consumer,
                    "kind": u.kind,
                    "variables": list(u.variables),
                    "required": u.required,
                }
                for u in sorted(usages, key=lambda x: (x.path, x.consumer, x.label))
            ],
            "variables": {
                name: {
                    "type": spec.value_type,
                    "required": spec.required,
                    "default": spec.default,
                    "maxLength": spec.max_length,
                }
                for name, spec in sorted(VARIABLES.items())
            },
            "scenes": fixed_scenes,
            "tools": tool_schemas,
        }
    )


def title_for_asset(path: str, body: str) -> str:
    """从 Markdown 首行标题或 JSON 元数据提取资产可读标题。"""
    if path.endswith(".json"):
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict):
                for key in ("title", "name"):
                    val = parsed.get(key)
                    if isinstance(val, str) and val.strip():
                        return val.strip()[:80]
        except json.JSONDecodeError:
            pass
    for line in body.splitlines():
        stripped = line.strip().lstrip("#").strip("*").strip()
        if stripped:
            return stripped[:80]
    return path.rsplit("/", 1)[-1]


def _walk_traversable(node, prefix: str = "") -> list[tuple[str, str]]:
    """递归遍历 importlib.resources 目录，仅收集 .md / .json 常规文件并跳过软链接。"""
    collected: list[tuple[str, str]] = []
    for child in sorted(node.iterdir(), key=lambda item: item.name):
        name = child.name
        if name.startswith("__") or name == "legacy_layout.json":
            continue
        # 若底层落在真实文件系统上，显式跳过符号链接防止目录逃逸
        if isinstance(child, Path) and child.is_symlink():
            continue
        rel = f"{prefix}/{name}" if prefix else name
        if child.is_dir():
            collected.extend(_walk_traversable(child, rel))
        elif child.is_file() and rel.endswith((".md", ".json")):
            collected.append((rel, child.read_text(encoding="utf-8")))
    return collected


def bundled_files() -> dict[str, BundledFile]:
    """枚举随包出厂的全部规范资产，并以代码权威 Schema 校准工具 JSON。"""
    root = resources.files("compass_agent.prompts")
    raw_entries = dict(_walk_traversable(root))
    tools = code_tool_definitions()
    examples = default_tool_examples()

    # 确保所有代码内建工具都导出代码权威 Schema；若随包已有工具 JSON 则保留其描述与示例
    for tool_name, definition in tools.items():
        tool_path = f"tools/{tool_name}.json"
        existing = raw_entries.get(tool_path)
        asset_dict = build_tool_asset_from_definition(
            definition, examples=examples.get(tool_name, [])
        )
        if existing is not None:
            try:
                parsed = json.loads(existing)
                if isinstance(parsed, dict):
                    if isinstance(parsed.get("description"), str) and parsed["description"].strip():
                        asset_dict["description"] = parsed["description"]
                    if isinstance(parsed.get("parameters"), dict):
                        # 以代码权威 Schema 为底本递归合并随包参数级 description 注释
                        asset_dict["parameters"] = merge_schema_descriptions(
                            asset_dict["parameters"], parsed["parameters"]
                        )
                    if isinstance(parsed.get("examples"), list):
                        asset_dict["examples"] = parsed["examples"]
            except json.JSONDecodeError:
                pass
        raw_entries[tool_path] = json.dumps(asset_dict, ensure_ascii=False, indent=2) + "\n"

    # 若随包尚未写出 scenes.json，则从代码权威目录派生初始版本
    scenes_path = "support/routing/scenes.json"
    if scenes_path not in raw_entries:
        scenes_payload = {
            "version": POLICY_VERSION,
            "scenes": [{**scene, "examples": []} for scene in code_scenes()],
        }
        raw_entries[scenes_path] = json.dumps(scenes_payload, ensure_ascii=False, indent=2) + "\n"

    result: dict[str, BundledFile] = {}
    for raw_path in sorted(raw_entries):
        path = normalize_path(raw_path)
        body = raw_entries[raw_path]
        byte_count = validate_body(body)
        result[path] = BundledFile(
            path=path,
            body=body,
            sha256=sha256_text(body),
            byte_count=byte_count,
            title=title_for_asset(path, body),
        )
    return result


def bundled_package_digest(files: Mapping[str, BundledFile] | None = None) -> str:
    """计算整包出厂提示词目录的确定性 SHA-256 摘要，用于导入预览与提交核对。"""
    items = bundled_files() if files is None else files
    return canonical_hash({path: item.sha256 for path, item in sorted(items.items())})


# 各结构化 JSON 资产必须具备的顶层/二级键路径
_GROUPED_REQUIRED_KEYS: dict[str, tuple[tuple[str, ...], ...]] = {
    "shared/execution.json": (
        ("stages", "identify"),
        ("stages", "plan"),
        ("stages", "query"),
        ("stages", "analyze"),
        ("stages", "generate"),
        ("skills", "metric-check"),
        ("skills", "report-outline"),
    ),
    "shared/policies.json": (
        ("policies", "plan-required"),
        ("policies", "workflow"),
        ("policies", "tool-limit"),
        ("policies", "output-json"),
        ("policies", "output-schema"),
        ("policies", "retail-scope"),
        ("policies", "semantic-guidance"),
    ),
    "shared/tool-guidance.json": (
        ("guidance", "database_query"),
        ("guidance", "schedule-guidance"),
        ("guidance", "schedule-unavailable"),
        ("guidance", "workflow-label"),
    ),
    "support/routing/instructions.json": (
        ("instructions", "classify-jev"),
        ("instructions", "classify-flash"),
        ("instructions", "classify-flash-managed"),
        ("instructions", "deliverable-intent"),
        ("instructions", "business"),
        ("instructions", "clarify"),
        ("instructions", "restricted"),
        ("instructions", "handoff"),
        ("instructions", "off-topic"),
    ),
    "support/starters/analysis.json": (("groups",), ("saved-workflow",)),
    "support/starters/semantic-analysis.json": (("groups",),),
}


def validate_asset_body(
    path: str,
    body: str,
    *,
    policy_version: str = POLICY_VERSION,
) -> list[TemplateIssue]:
    """统一校验单个资产（Markdown 模板或结构化 JSON）的正文合法性。

    被草稿保存预览、单文件发布、整体发布与 CLI 同步共用。
    """
    issues: list[TemplateIssue] = []
    try:
        validate_body(body)
    except Exception as exc:
        code = getattr(exc, "code", "invalid_prompt_body")
        return [TemplateIssue(path, code, "正文不能为空且不能超过 256 KiB")]

    allowed_vars = allowed_variables_for_path(path, policy_version)
    if path.startswith("tools/") and path.endswith(".json"):
        tool_name = path.removeprefix("tools/").removesuffix(".json")
        tools = code_tool_definitions()
        if tool_name in tools:
            _, tool_issues = validate_tool(path, body, tools[tool_name])
            issues.extend(tool_issues)
        else:
            _, json_issues = validate_grouped_json(path, body)
            issues.extend(json_issues)
        return issues

    if path == "support/routing/scenes.json":
        _, scene_issues = validate_scenes(path, body, code_scenes())
        issues.extend(scene_issues)
        return issues

    if path.endswith(".json"):
        parsed, json_issues = validate_grouped_json(
            path, body, _GROUPED_REQUIRED_KEYS.get(path, ())
        )
        issues.extend(json_issues)
        if parsed is not None:
            # 递归校验 JSON 字符串值中出现的模板占位符是否合法
            def _walk_strings(val: Any) -> None:
                if isinstance(val, str):
                    issues.extend(validate_template_variables(val, allowed_vars, path=path))
                elif isinstance(val, dict):
                    for sub in val.values():
                        _walk_strings(sub)
                elif isinstance(val, list):
                    for sub in val:
                        _walk_strings(sub)

            _walk_strings(parsed)
        return issues

    # Markdown 提示词文件：校验模板语法与允许变量集合
    issues.extend(validate_template_variables(body, allowed_vars, path=path))
    return issues
