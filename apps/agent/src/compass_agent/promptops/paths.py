"""提示词规范路径校验、正文大小校验与确定性摘要工具。

关键不变量：
- 路径统一归一化为 Unicode NFC、相对 POSIX 分段，扩展名限定 .md / .json；
- portable_key 为 NFC + casefold，用于唯一索引阻断 Windows/macOS 大小写碰撞；
- 正文 SHA-256 严格按 UTF-8 原文字节计算，保留空格与末尾换行。
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
from typing import Any

from compass_agent.promptops.errors import PromptOpsError

# 单文件正文大小上限：256 KiB（低于 BFF 2 MiB 响应上限且覆盖全部随包资产）
MAX_BODY_BYTES = 256 * 1024
ALLOWED_EXTENSIONS = (".md", ".json")


def normalize_path(raw: str) -> str:
    """校验并将资产路径归一化为标准 POSIX 相对路径。"""
    if not isinstance(raw, str) or not raw:
        raise PromptOpsError("invalid_prompt_path", 422)
    normalized = unicodedata.normalize("NFC", raw)
    if normalized != normalized.strip():
        raise PromptOpsError("invalid_prompt_path", 422)
    if "\\" in normalized or normalized.startswith("/") or normalized.endswith("/"):
        raise PromptOpsError("invalid_prompt_path", 422)
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in normalized):
        raise PromptOpsError("invalid_prompt_path", 422)
    segments = normalized.split("/")
    if len(segments) > 12 or len(normalized) > 240:
        raise PromptOpsError("invalid_prompt_path", 422)
    for segment in segments:
        if not segment or segment in {".", ".."} or segment != segment.strip():
            raise PromptOpsError("invalid_prompt_path", 422)
    if not normalized.endswith(ALLOWED_EXTENSIONS):
        raise PromptOpsError("invalid_prompt_path", 422)
    return normalized


def portable_key(path: str) -> str:
    """计算跨平台防碰撞键（NFC + casefold）。"""
    return unicodedata.normalize("NFC", path).casefold()


def validate_body(body: str) -> int:
    """校验提示词正文非空且不超过 256 KiB，返回 UTF-8 字节数。"""
    if not isinstance(body, str) or not body:
        raise PromptOpsError("invalid_prompt_body", 422)
    encoded = body.encode("utf-8")
    if len(encoded) > MAX_BODY_BYTES:
        raise PromptOpsError("prompt_too_large", 413)
    return len(encoded)


def sha256_text(body: str) -> str:
    """计算 UTF-8 原文的小写十六进制 SHA-256 摘要。"""
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def canonical_hash(value: Any) -> str:
    """对可序列化 JSON 对象计算键序稳定的 SHA-256 摘要，用于清单、确认与幂等校验。"""
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
