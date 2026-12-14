"""四类产品交付校验、安全序列化与单次修正协议（对应 TECH_DESIGN.md §4.1）。

硬边界：
- 单份新增产物（看板 JSON、经营报告 Markdown、导出 CSV）限 512 KiB，整 Run 合计 2 MiB；
- 看板 ``DashboardDocumentV1`` 仅允许白名单组件类型（``metric``/``table``/``line``/``bar``），
  拒绝任意 HTML、脚本或外链 fetch URL，并核对所有 ``factRefs`` 来自已确认观察；
- CSV 导出强制防公式注入转义（``=``, ``+``, ``-``, ``@``, ``\\t``, ``\\r``）；
- 报告文件名由服务端规范化，打开与下载共用同一 UTF-8 字节串与 SHA-256。
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from hashlib import sha256
from typing import Any, Literal

# 两侧（Agent 生成端与 Web BFF 响应端）统一的单产物与整 Run 上限
SINGLE_ARTIFACT_LIMIT_BYTES = 512 * 1024
RUN_ARTIFACTS_LIMIT_BYTES = 2 * 1024 * 1024

ALLOWED_WIDGET_KINDS = frozenset({"metric", "table", "line", "bar"})
_DANGEROUS_PATTERN = re.compile(
    r"(<script\b|javascript:|vbscript:|data:text/html|onerror\s*=|onload\s*=|https?://)",
    re.IGNORECASE,
)
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_SAFE_FILENAME_CHARS = re.compile(r"[^\w\-\u4e00-\u9fff]+")


@dataclass(frozen=True, slots=True)
class DeliveryArtifactCandidate:
    """通过宿主验证、可与终态答复同事务落库的持久化产物候选。"""

    slot: str  # 逻辑槽位，用于 uuid5(run_id, f"{node_key}:{slot}") 确定性生成产物 ID
    filename: str
    media_type: Literal["application/json", "text/markdown", "text/csv"]
    document_kind: Literal["dashboard", "report", "csv"]
    content: bytes
    sha256: str
    summary_text: str
    fact_refs: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DeliveryValidationResult:
    """交付内容验证结果：通过时返回规范产物与最终对话答复，失败时返回可修正项列表。"""

    ok: bool
    answer_text: str = ""
    artifacts: tuple[DeliveryArtifactCandidate, ...] = ()
    errors: tuple[str, ...] = ()


def sanitize_filename(raw_title: str, extension: str, *, fallback: str = "compass-delivery") -> str:
    """服务端规范化下载文件名，去除路径穿越与非法字符并限制长度。"""
    stem = _SAFE_FILENAME_CHARS.sub("-", (raw_title or "").strip()).strip("-_")
    if not stem:
        stem = fallback
    stem = stem[:64]
    ext = extension if extension.startswith(".") else f".{extension}"
    return f"{stem}{ext}"


def _contains_dangerous_markup(value: Any) -> bool:
    """递归检查 JSON 文本字段中是否混入脚本、危险协议或外部拉取 URL。"""
    if isinstance(value, str):
        return bool(_DANGEROUS_PATTERN.search(value))
    if isinstance(value, dict):
        return any(_contains_dangerous_markup(v) for v in value.values())
    if isinstance(value, list):
        return any(_contains_dangerous_markup(v) for v in value)
    return False


def format_safe_csv(columns: list[str], rows: list[list[Any]]) -> bytes:
    """生成 RFC 4180 CSV 并对以公式字符开头的不受信单元格加前导单引号防护。"""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")

    def _clean(cell: Any) -> str:
        text = "" if cell is None else str(cell)
        if text and text[0] in _FORMULA_PREFIXES:
            return "'" + text
        return text

    writer.writerow([_clean(col) for col in columns])
    for row in rows:
        writer.writerow([_clean(cell) for cell in row])
    encoded = buf.getvalue().encode("utf-8")
    if len(encoded) > SINGLE_ARTIFACT_LIMIT_BYTES:
        raise ValueError(
            f"CSV 导出超出 {SINGLE_ARTIFACT_LIMIT_BYTES // 1024} KiB 上限，请缩小筛选范围"
        )
    return encoded


def dashboard_output_schema() -> dict[str, Any]:
    """看板交付阶段传入模型的受限 JSON Schema。"""
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["summary", "dashboard"],
        "properties": {
            "summary": {"type": "string", "minLength": 1, "maxLength": 4000},
            "dashboard": {
                "type": "object",
                "additionalProperties": False,
                "required": ["schemaVersion", "title", "scopeLabel", "asOf", "widgets"],
                "properties": {
                    "schemaVersion": {"const": "1"},
                    "title": {"type": "string", "minLength": 1, "maxLength": 120},
                    "scopeLabel": {"type": "string", "minLength": 1, "maxLength": 200},
                    "asOf": {"type": "string", "minLength": 1, "maxLength": 80},
                    "filters": {
                        "type": "array",
                        "maxItems": 8,
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["key", "label", "options"],
                            "properties": {
                                "key": {"type": "string", "minLength": 1, "maxLength": 40},
                                "label": {"type": "string", "minLength": 1, "maxLength": 60},
                                "options": {
                                    "type": "array",
                                    "maxItems": 30,
                                    "items": {"type": "string", "maxLength": 80},
                                },
                            },
                        },
                    },
                    "widgets": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 12,
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["id", "kind", "title"],
                            "properties": {
                                "id": {"type": "string", "minLength": 1, "maxLength": 48},
                                "kind": {"enum": ["metric", "table", "line", "bar"]},
                                "title": {"type": "string", "minLength": 1, "maxLength": 120},
                                "unit": {"type": "string", "maxLength": 32},
                                "value": {"type": ["string", "number", "null"]},
                                "delta": {"type": ["string", "null"], "maxLength": 64},
                                "status": {"enum": ["ok", "empty", "missing"]},
                                "note": {"type": "string", "maxLength": 300},
                                "columns": {
                                    "type": "array",
                                    "maxItems": 16,
                                    "items": {"type": "string", "maxLength": 80},
                                },
                                "rows": {
                                    "type": "array",
                                    "maxItems": 200,
                                    "items": {"type": "array", "maxItems": 16},
                                },
                                "factRefs": {
                                    "type": "array",
                                    "maxItems": 16,
                                    "items": {"type": "string", "maxLength": 120},
                                },
                            },
                        },
                    },
                },
            },
        },
    }


def report_output_schema() -> dict[str, Any]:
    """经营报告交付阶段传入模型的受限 JSON Schema（对话摘要与完整 Markdown 正文同源）。"""
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["summary", "title", "markdown"],
        "properties": {
            "summary": {"type": "string", "minLength": 1, "maxLength": 4000},
            "title": {"type": "string", "minLength": 1, "maxLength": 120},
            "markdown": {"type": "string", "minLength": 20, "maxLength": 450000},
            "factRefs": {
                "type": "array",
                "maxItems": 32,
                "items": {"type": "string", "maxLength": 120},
            },
        },
    }


def validate_dashboard_delivery(
    raw_text: str,
    *,
    accepted_fact_ids: frozenset[str] = frozenset(),
) -> DeliveryValidationResult:
    """校验模型产出的看板 JSON（白名单组件、FactRef 绑定、无脚本/外链与 512 KiB 限额）。"""
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        return DeliveryValidationResult(ok=False, errors=(f"看板输出不是合法 JSON：{exc.msg}",))

    if not isinstance(parsed, dict):
        return DeliveryValidationResult(ok=False, errors=("看板输出根节点必须为 JSON 对象",))

    summary = str(parsed.get("summary") or "").strip()
    doc = parsed.get("dashboard")
    errors: list[str] = []
    if not summary:
        errors.append("缺少 summary 对话摘要")
    if not isinstance(doc, dict):
        errors.append("缺少 dashboard 文档对象")
        return DeliveryValidationResult(ok=False, errors=tuple(errors))

    if str(doc.get("schemaVersion")) != "1":
        errors.append("dashboard.schemaVersion 必须为 '1'")
    title = str(doc.get("title") or "").strip()
    if not title:
        errors.append("dashboard.title 不能为空")
    if not str(doc.get("scopeLabel") or "").strip():
        errors.append("dashboard.scopeLabel 不能为空")
    if not str(doc.get("asOf") or "").strip():
        errors.append("dashboard.asOf 不能为空")

    widgets = doc.get("widgets")
    all_fact_refs: list[str] = []
    if not isinstance(widgets, list) or not widgets:
        errors.append("dashboard.widgets 至少包含 1 个可视化组件")
    else:
        seen_ids: set[str] = set()
        for idx, widget in enumerate(widgets):
            if not isinstance(widget, dict):
                errors.append(f"widgets[{idx}] 必须为对象")
                continue
            wid = str(widget.get("id") or "").strip()
            wkind = str(widget.get("kind") or "").strip()
            if not wid or wid in seen_ids:
                errors.append(f"widgets[{idx}] 缺少或存在重复的 id")
            seen_ids.add(wid)
            if wkind not in ALLOWED_WIDGET_KINDS:
                errors.append(f"widgets[{idx}] 使用了非白名单组件类型：{wkind!r}")
            for ref in widget.get("factRefs") or ():
                ref_str = str(ref).strip()
                if ref_str:
                    all_fact_refs.append(ref_str)
                    if ref_str not in accepted_fact_ids:
                        errors.append(f"widgets[{idx}] 引用了未核实的 factRef：{ref_str}")

    if _contains_dangerous_markup(doc):
        errors.append("看板文档禁止包含脚本、原始 HTML 或外部 URL")

    if errors:
        return DeliveryValidationResult(ok=False, errors=tuple(errors))

    encoded = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if len(encoded) > SINGLE_ARTIFACT_LIMIT_BYTES:
        return DeliveryValidationResult(
            ok=False,
            errors=(f"看板快照大小 {len(encoded)} 字节超出 512 KiB 上限，请减少明细行数",),
        )

    artifact = DeliveryArtifactCandidate(
        slot="dashboard",
        filename=sanitize_filename(title, ".json", fallback="dashboard"),
        media_type="application/json",
        document_kind="dashboard",
        content=encoded,
        sha256=sha256(encoded).hexdigest(),
        summary_text=summary,
        fact_refs=tuple(dict.fromkeys(all_fact_refs)),
    )
    return DeliveryValidationResult(ok=True, answer_text=summary, artifacts=(artifact,))


def validate_report_delivery(
    raw_text: str,
    *,
    accepted_fact_ids: frozenset[str] = frozenset(),
) -> DeliveryValidationResult:
    """校验经营报告交付（兼容 JSON 包装或纯 Markdown，确保摘要与完整正文同源且 <= 512 KiB）。"""
    errors: list[str] = []
    fact_refs: list[str] = []
    summary = ""
    title = "经营分析报告"
    markdown_body = ""

    stripped = raw_text.strip()
    if stripped.startswith("{"):
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError as exc:
            return DeliveryValidationResult(ok=False, errors=(f"报告 JSON 解析失败：{exc.msg}",))
        if not isinstance(parsed, dict):
            return DeliveryValidationResult(
                ok=False, errors=("报告输出必须为 JSON 对象或 Markdown",)
            )
        summary = str(parsed.get("summary") or "").strip()
        title = str(parsed.get("title") or title).strip()
        markdown_body = str(parsed.get("markdown") or "").strip()
        for ref in parsed.get("factRefs") or ():
            ref_str = str(ref).strip()
            if ref_str:
                fact_refs.append(ref_str)
                if ref_str not in accepted_fact_ids:
                    errors.append(f"报告引用了未核实的 factRef：{ref_str}")
    else:
        markdown_body = stripped
        first_line = next(
            (ln.strip().lstrip("#").strip() for ln in stripped.splitlines() if ln.strip()), ""
        )
        if first_line:
            title = first_line[:80]
        summary = markdown_body[:600]

    if not summary:
        errors.append("缺少报告对话摘要")
    if len(markdown_body) < 20:
        errors.append("报告正文过短，缺少完整分析内容")
    if re.search(r"<script\b|javascript:", markdown_body, re.IGNORECASE):
        errors.append("报告 Markdown 禁止包含原始脚本或危险链接")

    if errors:
        return DeliveryValidationResult(ok=False, errors=tuple(errors))

    encoded = (markdown_body.rstrip("\n") + "\n").encode("utf-8")
    if len(encoded) > SINGLE_ARTIFACT_LIMIT_BYTES:
        return DeliveryValidationResult(
            ok=False,
            errors=(f"报告正文大小 {len(encoded)} 字节超出 512 KiB 上限，请精简明细",),
        )

    artifact = DeliveryArtifactCandidate(
        slot="report",
        filename=sanitize_filename(title, ".md", fallback="business-report"),
        media_type="text/markdown",
        document_kind="report",
        content=encoded,
        sha256=sha256(encoded).hexdigest(),
        summary_text=summary,
        fact_refs=tuple(dict.fromkeys(fact_refs)),
    )
    return DeliveryValidationResult(ok=True, answer_text=summary, artifacts=(artifact,))


def build_repair_message(
    repair_template: str,
    errors: tuple[str, ...],
    *,
    accepted_fact_ids: tuple[str, ...] | list[str] = (),
) -> str:
    """将受管修正指令模板、宿主校验错误与合法 factRef 清单拼接为单次修正提示。"""
    bullet_lines = "\n".join(f"- {err}" for err in errors)
    parts = [repair_template.strip(), f"以下为待修正的校验项：\n{bullet_lines}"]
    if accepted_fact_ids:
        refs = "、".join(accepted_fact_ids[:20])
        parts.append(f"本次已确认可引用的 factRefs 标识：{refs}")
    return "\n\n".join(parts)
