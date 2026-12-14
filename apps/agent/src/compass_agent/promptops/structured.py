"""结构化 JSON 提示词资产校验与工具声明装配（遵循 ASSET_MODEL_UPDATE.md）。

核心边界：
- 工具参数结构以代码中的 ToolSpec / ToolDefinition 为唯一权威来源；
- 校验 Schema 一致性时仅忽略 JSON Schema 的 ``description`` 注释键，
  名为 ``description`` 的真实业务参数（位于 properties 映射内）仍受严格结构校验；
- 工具示例 arguments 经 Draft202012Validator + FormatChecker 校验，且遵守 2000 字符上限。
"""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from compass_agent.promptops.template import TemplateIssue
from compass_agent.schemas import ToolDefinition

# ToolFunction.description 长度硬上限（与 schemas.py 对齐）
MAX_TOOL_TEXT_CHARS = 2000
MAX_SCHEMA_BYTES = 32 * 1024
MAX_SCHEMA_DEPTH = 12
MAX_EXAMPLE_BYTES = 4 * 1024
MAX_EXAMPLE_DEPTH = 8
MAX_TOOL_EXAMPLES = 10

# 场景固定路由属性，禁止在 PromptOps 在线修改（仍由代码权威持有）
SCENE_FIXED_FIELDS = (
    "scene_id",
    "category_id",
    "category_name",
    "task_type",
    "difficulty",
    "response_mode",
    "required_capabilities",
)


def _json_depth(value: Any, current: int = 1) -> int:
    """计算 JSON 嵌套深度，防止极端深层嵌套触发递归或性能问题。"""
    if isinstance(value, dict):
        if not value:
            return current
        return max(_json_depth(v, current + 1) for v in value.values())
    if isinstance(value, list):
        if not value:
            return current
        return max(_json_depth(v, current + 1) for v in value)
    return current


def strip_schema_descriptions(schema: Any) -> Any:
    """复制 JSON Schema 并仅剥离注释用途的 description 字段，保留名为 description 的真实属性。

    在 ``properties`` 映射内部，键名为业务字段名（例如 ``create_workflow``
    的 ``description`` 入参），不可剥离该键，但对其子 Schema 递归清理注释。
    """
    if isinstance(schema, list):
        return [strip_schema_descriptions(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    cleaned: dict[str, Any] = {}
    for key, val in schema.items():
        if key == "description":
            continue
        if key == "properties" and isinstance(val, dict):
            # properties 下的每个键都是业务参数名，保留所有键名仅递归清理其子 Schema 的注释
            cleaned[key] = {
                prop_name: strip_schema_descriptions(prop_schema)
                for prop_name, prop_schema in val.items()
            }
        elif key in {"$defs", "definitions"} and isinstance(val, dict):
            cleaned[key] = {
                def_name: strip_schema_descriptions(def_schema)
                for def_name, def_schema in val.items()
            }
        else:
            cleaned[key] = strip_schema_descriptions(val)
    return cleaned


def render_tool_description(asset: dict[str, Any]) -> str:
    """将工具资产的 description 与可选 examples 组合为最终暴露给模型的工具说明文本。"""
    base = str(asset.get("description") or "").strip()
    examples = asset.get("examples") or []
    if not examples:
        return base
    lines = [base, "", "调用示例："]
    for item in examples:
        desc = str(item.get("description") or "").strip()
        args_json = json.dumps(item.get("arguments", {}), ensure_ascii=False, separators=(",", ":"))
        lines.append(f"- {desc}：{args_json}")
    return "\n".join(lines)


def _validate_schema_descriptions(
    schema: Any,
    path: str,
    issues: list[TemplateIssue],
) -> None:
    """递归校验 JSON Schema 中所有注释级 description 字段必须为有界字符串（防注入非字符串对象）。"""
    if isinstance(schema, list):
        for item in schema:
            _validate_schema_descriptions(item, path, issues)
        return
    if not isinstance(schema, dict):
        return
    for key, val in schema.items():
        if key == "description":
            if not isinstance(val, str) or len(val) > MAX_TOOL_TEXT_CHARS:
                issues.append(
                    TemplateIssue(
                        path,
                        "tool_schema_immutable",
                        f"Schema description 注释须为 ≤{MAX_TOOL_TEXT_CHARS} 字符的字符串",
                    )
                )
        elif key == "properties" and isinstance(val, dict):
            # properties 下的键是业务字段名（含名为 description 的入参），对其子 Schema 递归检查
            for prop_schema in val.values():
                _validate_schema_descriptions(prop_schema, path, issues)
        elif key in {"$defs", "definitions"} and isinstance(val, dict):
            for def_schema in val.values():
                _validate_schema_descriptions(def_schema, path, issues)
        else:
            _validate_schema_descriptions(val, path, issues)


def merge_schema_descriptions(code_schema: Any, asset_schema: Any) -> Any:
    """以代码权威 JSON Schema 为结构底本，仅递归覆写资产中合法的字符串级 description 注释。

    当代码升级增删参数时，旧代次或随包资产绝不会覆写或破坏代码参数结构，仅保留匹配节点的文本注释。
    """
    if isinstance(code_schema, list):
        if isinstance(asset_schema, list) and len(asset_schema) == len(code_schema):
            return [
                merge_schema_descriptions(c_item, a_item)
                for c_item, a_item in zip(code_schema, asset_schema, strict=True)
            ]
        return deepcopy(code_schema)
    if not isinstance(code_schema, dict):
        return deepcopy(code_schema)

    merged: dict[str, Any] = {}
    asset_dict = asset_schema if isinstance(asset_schema, dict) else {}
    for key, c_val in code_schema.items():
        if key == "description":
            # 优先采纳资产侧合法字符串注释，否则沿用代码默认注释
            a_desc = asset_dict.get("description")
            if isinstance(a_desc, str) and len(a_desc) <= MAX_TOOL_TEXT_CHARS:
                merged[key] = a_desc
            else:
                merged[key] = deepcopy(c_val)
        elif key == "properties" and isinstance(c_val, dict):
            a_props = asset_dict.get("properties")
            a_props_dict = a_props if isinstance(a_props, dict) else {}
            merged[key] = {
                prop_name: merge_schema_descriptions(prop_schema, a_props_dict.get(prop_name))
                for prop_name, prop_schema in c_val.items()
            }
        elif key in {"$defs", "definitions"} and isinstance(c_val, dict):
            a_defs = asset_dict.get(key)
            a_defs_dict = a_defs if isinstance(a_defs, dict) else {}
            merged[key] = {
                def_name: merge_schema_descriptions(def_schema, a_defs_dict.get(def_name))
                for def_name, def_schema in c_val.items()
            }
        else:
            merged[key] = merge_schema_descriptions(c_val, asset_dict.get(key))

    # 若代码节点原先没有 description，而资产补充了合法字符串注释，则安全附加
    if "description" not in merged:
        a_desc = asset_dict.get("description")
        if isinstance(a_desc, str) and a_desc.strip() and len(a_desc) <= MAX_TOOL_TEXT_CHARS:
            merged["description"] = a_desc
    return merged


def apply_tool_asset(code_definition: ToolDefinition, asset: dict[str, Any]) -> ToolDefinition:
    """以代码权威 ToolDefinition 为结构底本，仅叠加已发布工具描述、示例与合法参数注释。"""
    rendered = render_tool_description(asset)
    if len(rendered) > MAX_TOOL_TEXT_CHARS:
        rendered = rendered[:MAX_TOOL_TEXT_CHARS]
    merged_params = merge_schema_descriptions(
        code_definition.function.parameters, asset.get("parameters")
    )
    return ToolDefinition.model_validate(
        {
            "type": code_definition.type,
            "function": {
                "name": code_definition.function.name,
                "description": rendered or code_definition.function.description,
                "parameters": merged_params,
            },
        }
    )


def build_tool_asset_from_definition(
    code_definition: ToolDefinition,
    *,
    examples: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """从代码权威 ToolDefinition 导出标准工具 JSON 资产结构。"""
    return {
        "name": code_definition.function.name,
        "description": code_definition.function.description,
        "parameters": deepcopy(code_definition.function.parameters),
        "examples": deepcopy(examples or []),
    }


def validate_tool(
    path: str,
    body: str,
    code_definition: ToolDefinition,
) -> tuple[dict[str, Any] | None, list[TemplateIssue]]:
    """校验工具 JSON 资产是否严格符合代码 Schema、示例校验与字符长度约束。"""
    issues: list[TemplateIssue] = []
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError as exc:
        return None, [
            TemplateIssue(path, "invalid_json", f"JSON 语法错误：{exc.msg}", exc.lineno, exc.colno)
        ]

    if not isinstance(parsed, dict):
        return None, [TemplateIssue(path, "invalid_tool_asset", "工具资产根节点必须为 JSON 对象")]

    allowed_keys = {"name", "description", "parameters", "examples"}
    unknown_keys = set(parsed) - allowed_keys
    if unknown_keys:
        issues.append(
            TemplateIssue(
                path, "invalid_tool_asset", f"工具资产包含未知字段：{sorted(unknown_keys)}"
            )
        )

    expected_name = code_definition.function.name
    if parsed.get("name") != expected_name:
        issues.append(
            TemplateIssue(
                path,
                "tool_schema_immutable",
                f"禁止修改工具名称（期望 {expected_name!r}，实际 {parsed.get('name')!r}）",
            )
        )

    description = parsed.get("description")
    if not isinstance(description, str) or not description.strip():
        issues.append(
            TemplateIssue(path, "invalid_tool_description", "工具 description 必须为非空字符串")
        )

    parameters = parsed.get("parameters")
    if not isinstance(parameters, dict):
        issues.append(
            TemplateIssue(path, "tool_schema_immutable", "工具 parameters 必须为 JSON Schema 对象")
        )
    else:
        raw_schema_bytes = len(
            json.dumps(parameters, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        )
        if raw_schema_bytes > MAX_SCHEMA_BYTES or _json_depth(parameters) > MAX_SCHEMA_DEPTH:
            issues.append(
                TemplateIssue(
                    path, "tool_schema_too_large", "工具参数 Schema 超出大小或嵌套深度上限"
                )
            )
        _validate_schema_descriptions(parameters, path, issues)
        if strip_schema_descriptions(parameters) != strip_schema_descriptions(
            code_definition.function.parameters
        ):
            issues.append(
                TemplateIssue(
                    path,
                    "tool_schema_immutable",
                    "禁止修改工具参数名称、类型、必填项或约束结构（仅允许编辑 description 注释）",
                )
            )

    examples = parsed.get("examples", [])
    if not isinstance(examples, list):
        issues.append(TemplateIssue(path, "invalid_tool_examples", "工具 examples 必须为数组"))
    else:
        if len(examples) > MAX_TOOL_EXAMPLES:
            issues.append(
                TemplateIssue(
                    path, "invalid_tool_examples", f"工具示例数量不能超过 {MAX_TOOL_EXAMPLES} 条"
                )
            )
        validator = Draft202012Validator(
            code_definition.function.parameters, format_checker=FormatChecker()
        )
        for idx, item in enumerate(examples):
            if not isinstance(item, dict) or set(item) != {"description", "arguments"}:
                issues.append(
                    TemplateIssue(
                        path,
                        "invalid_tool_examples",
                        f"第 {idx + 1} 条示例必须仅包含 description 与 arguments 字段",
                    )
                )
                continue
            if not isinstance(item["description"], str) or not item["description"].strip():
                issues.append(
                    TemplateIssue(
                        path,
                        "invalid_tool_examples",
                        f"第 {idx + 1} 条示例的 description 必须为非空字符串",
                    )
                )
            args = item["arguments"]
            if not isinstance(args, dict):
                issues.append(
                    TemplateIssue(
                        path,
                        "invalid_tool_examples",
                        f"第 {idx + 1} 条示例的 arguments 必须为 JSON 对象",
                    )
                )
                continue
            args_bytes = len(
                json.dumps(args, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            )
            if args_bytes > MAX_EXAMPLE_BYTES or _json_depth(args) > MAX_EXAMPLE_DEPTH:
                issues.append(
                    TemplateIssue(
                        path,
                        "invalid_tool_examples",
                        f"第 {idx + 1} 条示例的 arguments 超出大小或嵌套深度限制",
                    )
                )
                continue
            schema_errors = list(validator.iter_errors(args))
            if schema_errors:
                first_err = schema_errors[0]
                issues.append(
                    TemplateIssue(
                        path,
                        "invalid_tool_example_arguments",
                        f"第 {idx + 1} 条示例参数不符合代码 Schema：{first_err.message}",
                    )
                )

    if not issues:
        rendered = render_tool_description(parsed)
        if len(rendered) > MAX_TOOL_TEXT_CHARS:
            issues.append(
                TemplateIssue(
                    path,
                    "tool_description_too_long",
                    f"工具描述与示例合并长度 {len(rendered)} 超出 {MAX_TOOL_TEXT_CHARS} 字符上限",
                )
            )

    return (parsed if not issues else None), issues


def validate_scenes(
    path: str,
    body: str,
    code_scenes: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, list[TemplateIssue]]:
    """校验 40 场景聚合 JSON：固定路由属性不可改，描述与示例必须合法。"""
    issues: list[TemplateIssue] = []
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError as exc:
        return None, [
            TemplateIssue(path, "invalid_json", f"JSON 语法错误：{exc.msg}", exc.lineno, exc.colno)
        ]

    if not isinstance(parsed, dict) or not isinstance(parsed.get("scenes"), list):
        return None, [TemplateIssue(path, "invalid_scenes_asset", "场景目录必须包含 scenes 数组")]

    expected_by_id = {item["scene_id"]: item for item in code_scenes}
    seen_ids: set[str] = set()
    for idx, entry in enumerate(parsed["scenes"]):
        if not isinstance(entry, dict):
            issues.append(
                TemplateIssue(path, "invalid_scenes_asset", f"第 {idx + 1} 条场景必须为对象")
            )
            continue
        scene_id = entry.get("scene_id")
        if not isinstance(scene_id, str) or scene_id not in expected_by_id:
            issues.append(
                TemplateIssue(path, "scene_catalog_immutable", f"未知或非法场景 ID：{scene_id!r}")
            )
            continue
        if scene_id in seen_ids:
            issues.append(
                TemplateIssue(path, "scene_catalog_immutable", f"存在重复场景 ID：{scene_id}")
            )
            continue
        seen_ids.add(scene_id)
        expected = expected_by_id[scene_id]
        for field in SCENE_FIXED_FIELDS:
            if entry.get(field) != expected.get(field):
                issues.append(
                    TemplateIssue(
                        path,
                        "scene_catalog_immutable",
                        f"场景 {scene_id} 禁止修改固定路由属性 {field}",
                    )
                )
        if not isinstance(entry.get("name"), str) or not entry["name"].strip():
            issues.append(TemplateIssue(path, "invalid_scenes_asset", f"场景 {scene_id} 缺少名称"))
        if not isinstance(entry.get("description"), str) or not entry["description"].strip():
            issues.append(TemplateIssue(path, "invalid_scenes_asset", f"场景 {scene_id} 缺少描述"))
        examples = entry.get("examples", [])
        if not isinstance(examples, list) or any(
            not isinstance(ex, str) or not ex.strip() for ex in examples
        ):
            issues.append(
                TemplateIssue(
                    path,
                    "invalid_scenes_asset",
                    f"场景 {scene_id} 的 examples 必须为非空字符串数组",
                )
            )

    missing = sorted(set(expected_by_id) - seen_ids)
    if missing:
        issues.append(
            TemplateIssue(path, "scene_catalog_immutable", f"场景目录缺少必需场景：{missing}")
        )
    return (parsed if not issues else None), issues


def validate_grouped_json(
    path: str,
    body: str,
    required_paths: tuple[tuple[str, ...], ...] = (),
) -> tuple[dict[str, Any] | None, list[TemplateIssue]]:
    """校验职责分组指令 JSON 或启动卡片 JSON 的基本结构与必需键路径。"""
    issues: list[TemplateIssue] = []
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError as exc:
        return None, [
            TemplateIssue(path, "invalid_json", f"JSON 语法错误：{exc.msg}", exc.lineno, exc.colno)
        ]

    if not isinstance(parsed, dict):
        return None, [
            TemplateIssue(path, "invalid_json_object", "结构化 JSON 资产根节点必须为对象")
        ]

    for key_path in required_paths:
        cursor: Any = parsed
        missing = False
        for key in key_path:
            if not isinstance(cursor, dict) or key not in cursor:
                missing = True
                break
            cursor = cursor[key]
        if missing:
            joined = ".".join(key_path)
            issues.append(
                TemplateIssue(path, "missing_required_key", f"JSON 资产缺少必需字段：{joined}")
            )
    return (parsed if not issues else None), issues
