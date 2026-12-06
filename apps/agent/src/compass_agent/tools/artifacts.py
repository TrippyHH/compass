"""Run-scoped artifact store: registered bytes survive the executing subprocess."""

from __future__ import annotations

import base64
from hashlib import sha256
from uuid import UUID, uuid4

from compass_agent.schemas import ArtifactView

MAX_ARTIFACT_BYTES = 2 * 1024 * 1024
MAX_ARTIFACTS = 8


class ArtifactError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or "产物不可用。"
        super().__init__(code)


class ArtifactStore:
    def __init__(self) -> None:
        self._items: dict[UUID, tuple[ArtifactView, bytes]] = {}
        self._total = 0

    def add(
        self,
        *,
        name: str,
        media_type: str,
        content: bytes,
        step_id: UUID | None,
        tool_call_id: str | None,
    ) -> ArtifactView:
        if len(self._items) >= MAX_ARTIFACTS:
            raise ArtifactError("artifact_limit", "本次 Run 的产物数量超过上限。")
        if not 1 <= len(content) <= MAX_ARTIFACT_BYTES:
            raise ArtifactError("artifact_too_large", "产物大小超过上限。")
        if self._total + len(content) > MAX_ARTIFACT_BYTES * 2:
            raise ArtifactError("artifact_total_limit", "本次 Run 的产物总量超过上限。")
        artifact_id = uuid4()
        view = ArtifactView(
            artifact_id=artifact_id,
            name=name[:120],
            media_type=media_type,
            size=len(content),
            sha256=sha256(content).hexdigest(),
            step_id=step_id,
            tool_call_id=tool_call_id,
            content_base64=base64.b64encode(content).decode("ascii"),
        )
        self._items[artifact_id] = (view, content)
        self._total += len(content)
        return view

    def get(self, artifact_id: UUID) -> tuple[ArtifactView, bytes]:
        value = self._items.get(artifact_id)
        if value is None:
            raise ArtifactError("artifact_not_found", "未找到可读取的产物。")
        return value

    def views(self) -> list[ArtifactView]:
        return [item[0] for item in self._items.values()]

    def clear(self) -> None:
        self._items.clear()
        self._total = 0


__all__ = ["ArtifactError", "ArtifactStore", "MAX_ARTIFACT_BYTES", "MAX_ARTIFACTS"]
