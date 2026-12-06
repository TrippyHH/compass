"""由服务端代码生成的有界 CSV，只取本 Run 最近一次成功商品查询。"""

from __future__ import annotations

import base64
import csv
import io
from dataclasses import dataclass
from uuid import UUID

from compass_agent.schemas import AnalysisFile, AnalysisFileReady, AnalysisFileUnavailable

from .retail import RetailQueryResult

# 导出硬上限：超过任一项都不发布下载项，避免把大结果塞进 SSE 终态。
MAX_EXPORT_ROWS = 200
MAX_EXPORT_BYTES = 128 * 1024
HEADER = [
    "channel_code",
    "spu_code",
    "spu_name",
    "period_start",
    "period_end",
    "compare_start",
    "compare_end",
    "paid_cent",
    "compare_paid_cent",
    "delta_cent",
]


def _text(value: str) -> str:
    # 文本列以公式字符开头时加单引号转义；金额列仍保持纯数值。
    if value[:1] in {"=", "+", "-", "@", "\t", "\r"}:
        return "'" + value
    return value


def file_name(run_id: UUID) -> str:
    return f"retail-products-{run_id}.csv"


def build_file(run_id: UUID, result: RetailQueryResult | None) -> AnalysisFile:
    """把商品查询结果转换为 CSV 文件或明确的不可用状态。"""

    if result is None or result.dimension != "product":
        return AnalysisFileUnavailable(reason="no_product_result")
    if result.status != "ok" or not result.rows:
        return AnalysisFileUnavailable(reason="no_product_result")
    if len(result.rows) > MAX_EXPORT_ROWS:
        return AnalysisFileUnavailable(reason="export_too_large")
    # UTF-8 BOM + CRLF 便于 Excel 直接打开中文表头；字段交给 csv.writer 转义。
    buffer = io.StringIO()
    buffer.write("\ufeff")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(HEADER)
    for row in result.rows:
        writer.writerow(
            [
                _text(result.channel_code or ""),
                _text(row.code),
                _text(row.name),
                result.period.start.isoformat(),
                result.period.end.isoformat(),
                result.compare.start.isoformat() if result.compare else "",
                result.compare.end.isoformat() if result.compare else "",
                str(row.paid_cent),
                "" if row.compare_paid_cent is None else str(row.compare_paid_cent),
                "" if row.delta_cent is None else str(row.delta_cent),
            ]
        )
    data = buffer.getvalue().encode("utf-8")
    if len(data) > MAX_EXPORT_BYTES:
        return AnalysisFileUnavailable(reason="export_too_large")
    return AnalysisFileReady(
        name=file_name(run_id),
        size=len(data),
        content_base64=base64.b64encode(data).decode("ascii"),
    )


@dataclass(frozen=True, slots=True)
class ExportCandidate:
    """导出候选保留来源 Step 与调用 ID，便于服务端核对文件出处。"""

    step_id: UUID
    tool_call_id: str
    result: RetailQueryResult


__all__ = ["ExportCandidate", "build_file", "file_name", "MAX_EXPORT_BYTES", "MAX_EXPORT_ROWS"]
