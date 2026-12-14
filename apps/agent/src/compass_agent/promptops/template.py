"""PromptOps 单遍模板解析与字面渲染引擎。

设计边界（见 PROMPTOPS_TECH_DESIGN.md §2）：
- 仅支持 ``{{name}}`` 简单标识符占位符，禁止条件分支、函数调用、点路径或嵌套包含；
- 替换值为纯字面量，不做二次模板展开，彻底杜绝提示词模板注入；
- 试填预览、发布校验与 Runtime 装配共享同一解析函数，保证校验口径完全一致。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from compass_agent.promptops.errors import PromptOpsError

# 占位符变量名仅允许小写字母开头，后接小写字母、数字或下划线
_VAR_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


@dataclass(frozen=True)
class VariableSpec:
    """模板变量白名单声明。"""

    name: str
    value_type: str = "string"
    required: bool = True
    default: str | None = None
    max_length: int = 200
    description: str = ""
    sample: str = ""


@dataclass(frozen=True)
class TemplateIssue:
    """模板或结构化校验问题，附带 1-based 行列号便于编辑器精准定位。"""

    path: str
    code: str
    message: str
    line: int | None = None
    column: int | None = None


@dataclass(frozen=True)
class _Token:
    kind: str  # "text" | "var"
    value: str
    line: int
    column: int


def _line_col(text: str, index: int) -> tuple[int, int]:
    """将字符偏移换算为 1-based (line, column)。"""
    line = text.count("\n", 0, index) + 1
    last_nl = text.rfind("\n", 0, index)
    column = index + 1 if last_nl < 0 else index - last_nl
    return line, column


def parse_template(body: str, *, path: str = "") -> tuple[list[_Token], list[TemplateIssue]]:
    """单遍扫描普通文本与 ``{{name}}`` 占位符，返回 token 序列与语法错误列表。"""
    tokens: list[_Token] = []
    issues: list[TemplateIssue] = []
    pos = 0
    length = len(body)

    while pos < length:
        next_open = body.find("{{", pos)
        next_close = body.find("}}", pos)

        # 检查孤立的右定界符
        if next_close != -1 and (next_open == -1 or next_close < next_open):
            line, col = _line_col(body, next_close)
            issues.append(
                TemplateIssue(path, "unmatched_close", "存在未配对的模板结束符 }}", line, col)
            )
            if next_close > pos:
                tline, tcol = _line_col(body, pos)
                tokens.append(_Token("text", body[pos:next_close], tline, tcol))
            pos = next_close + 2
            continue

        if next_open == -1:
            tline, tcol = _line_col(body, pos)
            tokens.append(_Token("text", body[pos:], tline, tcol))
            break

        if next_open > pos:
            tline, tcol = _line_col(body, pos)
            tokens.append(_Token("text", body[pos:next_open], tline, tcol))

        open_line, open_col = _line_col(body, next_open)
        close_idx = body.find("}}", next_open + 2)
        if close_idx == -1:
            issues.append(
                TemplateIssue(
                    path, "unclosed_placeholder", "模板占位符缺少结束符 }}", open_line, open_col
                )
            )
            break

        # 防止内部再嵌套 {{
        inner = body[next_open + 2 : close_idx]
        if "{{" in inner:
            issues.append(
                TemplateIssue(
                    path,
                    "nested_placeholder",
                    "模板占位符内不允许嵌套 {{",
                    open_line,
                    open_col,
                )
            )
            pos = close_idx + 2
            continue

        name = inner.strip()
        if not _VAR_NAME.match(name):
            issues.append(
                TemplateIssue(
                    path,
                    "invalid_variable_name",
                    f"非法模板变量名或表达式：{inner!r}",
                    open_line,
                    open_col,
                )
            )
            pos = close_idx + 2
            continue

        tokens.append(_Token("var", name, open_line, open_col))
        pos = close_idx + 2

    return tokens, issues


def extract_variables(body: str, *, path: str = "") -> tuple[tuple[str, ...], list[TemplateIssue]]:
    """提取模板中按出现顺序去重的变量名列表及语法问题。"""
    tokens, issues = parse_template(body, path=path)
    seen: list[str] = []
    for token in tokens:
        if token.kind == "var" and token.value not in seen:
            seen.append(token.value)
    return tuple(seen), issues


def validate_template_variables(
    body: str,
    allowed: Mapping[str, VariableSpec],
    *,
    path: str = "",
) -> list[TemplateIssue]:
    """校验模板语法以及全部占位符是否都在允许变量白名单中。"""
    tokens, issues = parse_template(body, path=path)
    for token in tokens:
        if token.kind == "var" and token.value not in allowed:
            issues.append(
                TemplateIssue(
                    path,
                    "unknown_variable",
                    f"变量 {{{{{token.value}}}}} 不在该提示词允许使用的变量清单中",
                    token.line,
                    token.column,
                )
            )
    return issues


def render_template(
    body: str,
    values: Mapping[str, str],
    allowed: Mapping[str, VariableSpec] | None = None,
    *,
    path: str = "",
) -> str:
    """执行单遍字面量模板渲染，校验必填值、类型与长度约束。"""
    tokens, issues = parse_template(body, path=path)
    if issues:
        first = issues[0]
        raise PromptOpsError(
            "invalid_template",
            422,
            detail={
                "issues": [
                    {
                        "path": item.path,
                        "code": item.code,
                        "message": item.message,
                        "line": item.line,
                        "column": item.column,
                    }
                    for item in issues
                ],
                "first": first.message,
            },
        )

    parts: list[str] = []
    for token in tokens:
        if token.kind == "text":
            parts.append(token.value)
            continue
        name = token.value
        spec = allowed.get(name) if allowed is not None else None
        if allowed is not None and spec is None:
            raise PromptOpsError(
                "unknown_variable",
                422,
                detail={"variable": name, "path": path, "line": token.line, "column": token.column},
            )
        raw_value = values.get(name)
        if raw_value is None or raw_value == "":
            if spec is not None and spec.default is not None:
                resolved = spec.default
            else:
                raise PromptOpsError(
                    "missing_variable",
                    422,
                    detail={
                        "variable": name,
                        "path": path,
                        "line": token.line,
                        "column": token.column,
                    },
                )
        else:
            if not isinstance(raw_value, str):
                raise PromptOpsError("invalid_variable_value", 422, detail={"variable": name})
            resolved = raw_value
        if spec is not None:
            if len(resolved) > spec.max_length:
                raise PromptOpsError(
                    "variable_too_long",
                    422,
                    detail={"variable": name, "maxLength": spec.max_length},
                )
            if spec.value_type == "integer" and not resolved.isdigit():
                raise PromptOpsError("invalid_variable_value", 422, detail={"variable": name})
        # 直接拼接字面值，永不再次解析花括号
        parts.append(resolved)
    return "".join(parts)
