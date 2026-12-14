"""PromptOps 领域错误定义与 HTTP 状态映射。

所有 PromptOps 业务异常统一携带稳定错误码与建议 HTTP 状态码，便于 API 层
透传 403/404/409/413/422/503，同时避免泄露底层数据库或文件路径细节。
"""

from __future__ import annotations

from typing import Any


class PromptOpsError(Exception):
    """PromptOps 统一领域异常基类。"""

    def __init__(
        self,
        code: str,
        status: int = 422,
        *,
        detail: dict[str, Any] | None = None,
        current_version: int | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.detail = detail or {}
        self.current_version = current_version


class NoPublishedBaseline(PromptOpsError):
    """尚未完成首次整体发布（prompt_head.generation 为空）时的 Fail-Closed 异常。"""

    def __init__(self) -> None:
        super().__init__("prompt_baseline_missing", 503)


class IncompatibleGeneration(PromptOpsError):
    """目标代次缺少当前代码必需路径或策略版本不兼容。"""

    def __init__(self, missing_paths: list[str] | None = None) -> None:
        super().__init__(
            "prompt_generation_incompatible",
            503,
            detail={"missingPaths": missing_paths or []},
        )


class IncompleteGeneration(PromptOpsError):
    """代次清单摘要、版本记录或正文 SHA-256 校验失败（数据完整性受损）。"""

    def __init__(self, generation: int) -> None:
        super().__init__(
            "prompt_generation_incomplete",
            503,
            detail={"generation": generation},
        )
