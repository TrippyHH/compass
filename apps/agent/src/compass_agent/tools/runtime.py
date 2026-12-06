"""Builtin M4 tools: bounded Python analysis, artifact read and approval-only action."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import UUID

from compass_agent.schemas import ArtifactView, ToolDefinition, ToolFunction
from compass_agent.settings import get_settings

from .artifacts import ArtifactError, ArtifactStore
from .contracts import (
    ToolInvocation,
    ToolOutcome,
    ToolPolicy,
    ToolRejected,
    ToolSpec,
)
from .dispatcher import ToolDispatcher
from .registry import ToolRegistry


def _default_runner() -> Path:
    current = Path(__file__).resolve()
    candidates = [current.parents[index] / "python-runner" / "run.py" for index in range(1, 6)]
    candidates.append(Path.cwd() / "python-runner" / "run.py")
    return next((path for path in candidates if path.is_file()), candidates[0])


RUNNER = _default_runner()
MAX_CODE_BYTES = 20_000
MAX_INPUT_BYTES = 128_000
ANALYSIS_TIMEOUT = 30.0


def _definition(name: str, description: str, parameters: dict) -> ToolDefinition:
    return ToolDefinition(
        function=ToolFunction(name=name, description=description, parameters=parameters)
    )


PYTHON_DEFINITION = _definition(
    "python_analysis",
    "在受限 Python 子进程中计算分析指标；代码把结果赋给 result，图表写入 output/*.png。",
    {
        "type": "object",
        "properties": {
            "code": {"type": "string", "minLength": 1, "maxLength": MAX_CODE_BYTES},
            "data": {"type": "object"},
        },
        "required": ["code"],
        "additionalProperties": False,
    },
)
READ_ARTIFACT_DEFINITION = _definition(
    "read_artifact",
    "读取本次 Run 已登记的图像产物，返回元数据和小文件内容。",
    {
        "type": "object",
        "properties": {"artifactId": {"type": "string", "minLength": 1, "maxLength": 64}},
        "required": ["artifactId"],
        "additionalProperties": False,
    },
)
APPLY_BUDGET_DEFINITION = _definition(
    "apply_budget",
    "提交有副作用的广告预算调整动作；必须进入人工审批，派发前不会执行。",
    {
        "type": "object",
        "properties": {
            "activity": {"type": "string", "maxLength": 120},
            "channelCode": {"type": "string", "maxLength": 24},
            "adjustmentCent": {"type": "integer"},
        },
        "additionalProperties": False,
    },
)


def _bounded(payload: dict, limit: int = 8192) -> str:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    while len(text.encode("utf-8")) > limit:
        if isinstance(payload.get("data"), dict) and payload["data"]:
            payload["data"] = dict(
                list(payload["data"].items())[: max(1, len(payload["data"]) // 2)]
            )
            payload["truncated"] = True
        else:
            text = text[:limit]
            break
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return text


def _python_env() -> dict[str, str]:
    if os.name != "nt":
        return {}
    return {key: value for key in ("SystemRoot", "TEMP", "TMP") if (value := os.environ.get(key))}


async def _python_handler(arguments: dict, invocation: ToolInvocation) -> ToolOutcome:
    code = arguments.get("code")
    data = arguments.get("data") or {}
    if not isinstance(code, str) or not 1 <= len(code.encode("utf-8")) <= MAX_CODE_BYTES:
        raise ToolRejected("invalid_tool_arguments", "code 长度不合法。")
    if not isinstance(data, dict) or len(json.dumps(data).encode("utf-8")) > MAX_INPUT_BYTES:
        raise ToolRejected("invalid_tool_arguments", "data 过大或不是对象。")
    with tempfile.TemporaryDirectory(prefix="compass-analysis-") as temp:
        root = Path(temp)
        output = root / "output"
        output.mkdir()
        input_path = root / "input.json"
        result_path = root / "result.json"
        input_path.write_text(json.dumps({"code": code, "data": data}), encoding="utf-8")

        def run_process() -> int:
            completed = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(RUNNER),
                    str(input_path),
                    str(result_path),
                    str(output),
                ],
                cwd=str(root),
                env=_python_env(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=ANALYSIS_TIMEOUT,
                check=False,
            )
            return completed.returncode

        try:
            returncode = await asyncio.to_thread(run_process)
        except subprocess.TimeoutExpired as exc:
            raise ToolRejected("analysis_timeout", "Python 分析超过执行时限。") from exc
        if returncode != 0 or not result_path.is_file():
            raise ToolRejected("analysis_failed", "Python 分析未能完成。")
        try:
            payload = json.loads(result_path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ToolRejected("analysis_failed", "Python 分析没有返回有效结果。") from exc
        if payload.get("status") != "ok":
            return ToolOutcome(
                status="error",
                data={"stdout": payload.get("stdout", ""), "message": payload.get("message", "")},
                error_code="analysis_failed",
            )
        artifacts: list[ArtifactView] = []
        for item in payload.get("artifacts", [])[:3]:
            try:
                content = base64.b64decode(item["content_base64"], validate=True)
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
        return ToolOutcome(
            status="ok",
            data={"result": payload.get("result"), "stdout": payload.get("stdout", "")},
            artifacts=artifacts,
        )


async def _read_artifact(arguments: dict, invocation: ToolInvocation) -> ToolOutcome:
    try:
        artifact_id = UUID(str(arguments.get("artifactId")))
        view, content = invocation.artifacts.get(artifact_id)
    except (ValueError, ArtifactError) as exc:
        code = getattr(exc, "code", "artifact_not_found")
        raise ToolRejected(code, "未找到可读取的产物。") from exc
    payload = {
        "artifact": view.model_dump(mode="json", exclude={"content_base64"}),
        "contentBase64": base64.b64encode(content).decode("ascii") if len(content) <= 65536 else "",
    }
    return ToolOutcome(status="ok", data=payload)


async def _approval_handler(arguments: dict, invocation: ToolInvocation) -> ToolOutcome:
    raise ToolRejected("approval_required", "该动作必须经过人工审批。")


def build_tool_runtime() -> tuple[ToolRegistry, ToolDispatcher]:
    registry = ToolRegistry()
    if get_settings().compass_sandbox_enabled:
        from .sandbox import OpenSandboxPython

        python_handler = OpenSandboxPython().run
    else:
        python_handler = _python_handler
    registry.register(
        ToolSpec(PYTHON_DEFINITION, ToolPolicy("local_artifact", "none"), python_handler)
    )
    registry.register(
        ToolSpec(READ_ARTIFACT_DEFINITION, ToolPolicy("read_only", "none"), _read_artifact)
    )
    registry.register(
        ToolSpec(
            APPLY_BUDGET_DEFINITION,
            ToolPolicy("external_write", "required"),
            _approval_handler,
        )
    )
    registry.freeze()
    return registry, ToolDispatcher(registry)


__all__ = [
    "ANALYSIS_TIMEOUT",
    "APPLY_BUDGET_DEFINITION",
    "ArtifactStore",
    "PYTHON_DEFINITION",
    "READ_ARTIFACT_DEFINITION",
    "build_tool_runtime",
]
