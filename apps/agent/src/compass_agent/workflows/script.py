"""Bounded JSON-line protocol to the Node workflow runner.

The guest has no I/O of its own: every `agent()` call becomes a frame that the
Agent host validates against a fixed profile before any Retail query runs.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

FRAME_BYTES = 64 * 1024


def _default_runner() -> Path:
    """Resolve the runner in a source checkout or in the packaged container."""
    current = Path(__file__).resolve()
    candidates = [current.parents[index] / "workflow-runner" / "run.mjs" for index in range(1, 6)]
    candidates.append(Path.cwd() / "workflow-runner" / "run.mjs")
    return next((path for path in candidates if path.is_file()), candidates[0])


RUNNER = _default_runner()


class WorkflowScriptError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


Dispatch = Callable[[str, dict], Awaitable[Any]]


def _node_env() -> dict[str, str]:
    # Keep the child free of secrets while retaining the Windows system variables
    # Node needs to start (empty env breaks DLL loading on Windows).
    if os.name != "nt":
        return {}
    env = {}
    for key in ("SystemRoot", "TEMP", "TMP"):
        value = os.environ.get(key)
        if value:
            env[key] = value
    return env


async def execute_script(
    source: str,
    args: dict,
    dispatch: Dispatch,
    *,
    timeout: float = 60.0,
    runner: Path | None = None,
) -> Any:
    node = shutil.which("node")
    path = runner or RUNNER
    if not node or not path.is_file():
        raise WorkflowScriptError("runner_unavailable")
    try:
        process = await asyncio.create_subprocess_exec(
            node,
            "--max-old-space-size=64",
            str(path),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            cwd=str(path.parent),
            env=_node_env(),
            limit=FRAME_BYTES,
        )
    except OSError as exc:
        raise WorkflowScriptError("runner_unavailable") from exc
    assert process.stdin is not None and process.stdout is not None
    writer = process.stdin
    write_lock = asyncio.Lock()
    tasks: set[asyncio.Task[None]] = set()

    async def send(message: dict) -> None:
        line = json.dumps(message, ensure_ascii=False, allow_nan=False).encode() + b"\n"
        if len(line) >= FRAME_BYTES:
            raise WorkflowScriptError("workflow_frame_limit")
        async with write_lock:
            writer.write(line)
            await writer.drain()

    async def answer(request_id: int, profile: str, value: Any) -> None:
        try:
            result = await dispatch(profile, value if isinstance(value, dict) else {})
            await send(
                {"type": "agentResult", "requestId": request_id, "ok": True, "value": result}
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            await send(
                {
                    "type": "agentResult",
                    "requestId": request_id,
                    "ok": False,
                    "error": "invalid_workflow_child",
                }
            )

    try:
        await send({"type": "start", "source": source, "args": args})
        deadline = asyncio.get_running_loop().time() + max(1.0, timeout)
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise WorkflowScriptError("script_timeout")
            try:
                raw = await asyncio.wait_for(process.stdout.readline(), timeout=remaining)
            except TimeoutError as exc:
                raise WorkflowScriptError("script_timeout") from exc
            if not raw:
                raise WorkflowScriptError("runner_exited")
            try:
                frame = json.loads(raw)
            except ValueError as exc:
                raise WorkflowScriptError("invalid_frame") from exc
            if not isinstance(frame, dict):
                raise WorkflowScriptError("invalid_frame")
            kind = frame.get("type")
            if kind == "agent":
                request_id = frame.get("requestId")
                profile = frame.get("profile")
                if not isinstance(request_id, int) or not isinstance(profile, str):
                    raise WorkflowScriptError("invalid_frame")
                task = asyncio.create_task(answer(request_id, profile, frame.get("input")))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
            elif kind == "result":
                return frame.get("value")
            elif kind == "error":
                raise WorkflowScriptError(str(frame.get("code") or "script_failed"))
            else:
                raise WorkflowScriptError("invalid_frame")
    finally:
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if process.returncode is None:
            process.kill()
        try:
            await asyncio.wait_for(process.wait(), timeout=3.0)
        except TimeoutError:
            pass


__all__ = ["FRAME_BYTES", "WorkflowScriptError", "execute_script"]
