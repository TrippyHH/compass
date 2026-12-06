"""OpenSandbox-backed Python analysis with explicit lifecycle cleanup."""

from __future__ import annotations

import asyncio
import base64
import json
from datetime import timedelta
from pathlib import Path

from compass_agent.schemas import ArtifactView
from compass_agent.settings import get_settings

from .artifacts import ArtifactError
from .contracts import ToolInvocation, ToolOutcome, ToolRejected

MAX_CODE_BYTES = 20_000
MAX_INPUT_BYTES = 128_000
MAX_ARTIFACTS = 3
MAX_ARTIFACT_BYTES = 2 * 1024 * 1024


def _runner_text() -> str:
    path = Path(__file__).resolve().parents[3] / "python-runner" / "run.py"
    return path.read_text(encoding="utf-8")


def _artifact_views(payload: dict, invocation: ToolInvocation) -> list[ArtifactView]:
    artifacts: list[ArtifactView] = []
    for item in payload.get("artifacts", [])[:MAX_ARTIFACTS]:
        try:
            content = base64.b64decode(item["content_base64"], validate=True)
            if not 1 <= len(content) <= MAX_ARTIFACT_BYTES:
                continue
            artifacts.append(
                invocation.artifacts.add(
                    name=str(item.get("name", "chart.png")),
                    media_type="image/png",
                    content=content,
                    step_id=invocation.step_id,
                    tool_call_id=invocation.tool_call_id,
                )
            )
        except (ArtifactError, KeyError, ValueError):
            continue
    return artifacts


class OpenSandboxPython:
    """Each call creates an isolated container and destroys it in a finally block."""

    def __init__(
        self,
        *,
        domain: str | None = None,
        image: str | None = None,
        timeout_seconds: int | None = None,
        ready_seconds: int | None = None,
    ) -> None:
        settings = get_settings()
        self.domain = domain or settings.compass_sandbox_domain
        self.image = image or settings.compass_sandbox_image
        self.timeout_seconds = timeout_seconds or settings.compass_sandbox_timeout_s
        self.ready_seconds = ready_seconds or settings.compass_sandbox_ready_timeout_s

    async def run(self, arguments: dict, invocation: ToolInvocation) -> ToolOutcome:
        code = arguments.get("code")
        data = arguments.get("data") or {}
        if not isinstance(code, str) or not 1 <= len(code.encode("utf-8")) <= MAX_CODE_BYTES:
            raise ToolRejected("invalid_tool_arguments", "code 长度不合法。")
        if not isinstance(data, dict) or len(json.dumps(data).encode("utf-8")) > MAX_INPUT_BYTES:
            raise ToolRejected("invalid_tool_arguments", "data 过大或不是对象。")

        from opensandbox import Sandbox
        from opensandbox.config import ConnectionConfig
        from opensandbox.models.execd import RunCommandOpts

        sandbox = None
        cleanup_error = False
        outcome: ToolOutcome | None = None
        try:
            config = ConnectionConfig(
                domain=self.domain,
                request_timeout=timedelta(seconds=max(10, self.timeout_seconds + 10)),
            )
            sandbox = await asyncio.wait_for(
                Sandbox.create(
                    self.image,
                    timeout=timedelta(seconds=max(30, self.timeout_seconds + 30)),
                    ready_timeout=timedelta(seconds=self.ready_seconds),
                    connection_config=config,
                    resource={"cpu": "1", "memory": "512Mi"},
                ),
                timeout=max(15, self.ready_seconds + 10),
            )
            await sandbox.commands.run(
                "mkdir -p /workspace/output",
                opts=RunCommandOpts(timeout=timedelta(seconds=10)),
            )
            await sandbox.files.write_file("/workspace/run.py", _runner_text(), mode=0)
            await sandbox.files.write_file(
                "/workspace/input.json",
                json.dumps({"code": code, "data": data}, ensure_ascii=False),
                mode=0,
            )
            execution = await asyncio.wait_for(
                sandbox.commands.run(
                    (
                        "python -I /workspace/run.py /workspace/input.json "
                        "/workspace/result.json /workspace/output"
                    ),
                    opts=RunCommandOpts(timeout=timedelta(seconds=self.timeout_seconds)),
                ),
                timeout=self.timeout_seconds + 10,
            )
            if execution.exit_code != 0:
                raise ToolRejected("analysis_failed", "Sandbox 内 Python 分析执行失败。")
            raw = await sandbox.files.read_file("/workspace/result.json")
            payload = json.loads(raw)
            if payload.get("status") != "ok":
                outcome = ToolOutcome(
                    status="error",
                    data={
                        "stdout": payload.get("stdout", ""),
                        "message": payload.get("message", ""),
                    },
                    error_code="analysis_failed",
                )
            else:
                outcome = ToolOutcome(
                    status="ok",
                    data={"result": payload.get("result"), "stdout": payload.get("stdout", "")},
                    artifacts=_artifact_views(payload, invocation),
                )
        except ToolRejected:
            raise
        except TimeoutError as exc:
            raise ToolRejected("analysis_timeout", "Sandbox 分析超过执行时限。") from exc
        except Exception as exc:
            raise ToolRejected(
                "sandbox_unavailable", f"OpenSandbox 不可用（{type(exc).__name__}）。"
            ) from exc
        finally:
            if sandbox is not None:
                try:
                    await sandbox.destroy()
                except Exception:
                    cleanup_error = True
        if cleanup_error:
            raise ToolRejected("sandbox_cleanup_unconfirmed", "Sandbox 计算资源未能确认回收。")
        if outcome is None:
            raise ToolRejected("analysis_failed", "Sandbox 未返回结果。")
        return outcome


__all__ = ["OpenSandboxPython"]
