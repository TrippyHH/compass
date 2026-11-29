"""Built-in simulated provider for the classroom reliability showcase.

The simulator plugs into the production LiteLLM adapter as its `completion`
callable, so requests still pass through the real adapter, output validation,
Runtime and ReliableExecutor. It never opens a socket and never touches a real
vendor or a Provider credential.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

from compass_agent.llm.errors import RuntimeFailure

SIMULATED_MODEL = "simulated/reliability-chat"
SIMULATED_TEXT = "模拟供应商返回：本月销售额环比增长 12%，主要来自华东渠道。"

SCENARIOS = (
    "normal",
    "recover_429",
    "recover_503",
    "attempts_exhausted",
    "auth_stop",
    "sent_timeout",
    "stream_interrupted",
    "schema_reject",
    "cancel",
    "overload",
    "cleanup_quarantine",
)


class SimulatedStatusError(Exception):
    """OpenAI-style rejection carrying a status code and no response body."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__(f"simulated rejection {status_code}")


def _usage(prompt: int | None, completion: int | None) -> Any:
    if prompt is None or completion is None:
        return None
    return SimpleNamespace(
        prompt_tokens=prompt,
        completion_tokens=completion,
        completion_tokens_details=SimpleNamespace(reasoning_tokens=0),
    )


def _chunk(text: str = "", finish: str | None = None, usage: Any = None) -> Any:
    delta = SimpleNamespace(content=text or None, tool_calls=None, reasoning_content=None)
    choices = [SimpleNamespace(delta=delta, finish_reason=finish)]
    return SimpleNamespace(choices=choices, usage=usage, model=SIMULATED_MODEL)


class _SimulatedStream:
    def __init__(self, scenario: str) -> None:
        self._scenario = scenario
        self._queue: deque[Any] = deque()
        self._finished = False
        if scenario == "cancel":
            # Long enough for the classroom operator to press stop.
            self._queue.extend([_chunk("正在分析"), 0.25] * 40)
            self._queue.append(_chunk("", finish="stop", usage=_usage(12, 6)))
        else:
            self._queue.append(_chunk("模拟供应商"))
            self._queue.append(_chunk("返回：本月销售额"))
            if scenario == "stream_interrupted":
                self._queue.append(_chunk("环比增长"))
                self._queue.append(RuntimeFailure("stream_interrupted"))
            elif scenario == "schema_reject":
                self._queue.clear()
                self._queue.append(_chunk('{"summary": 42}'))
                self._queue.append(_chunk("", finish="stop", usage=_usage(10, 8)))
            else:
                self._queue.append(
                    _chunk("环比增长 12%，主要来自华东渠道。", finish="stop", usage=_usage(18, 24))
                )

    def __aiter__(self) -> AsyncIterator[Any]:
        return self

    async def __anext__(self) -> Any:
        while self._queue:
            item = self._queue.popleft()
            if isinstance(item, float):
                await asyncio.sleep(item)
                continue
            if isinstance(item, BaseException):
                raise item
            return item
        self._finished = True
        raise StopAsyncIteration

    async def aclose(self) -> None:
        self._finished = True


class _FailingStream(_SimulatedStream):
    """A stream whose close cannot be confirmed; the slot stays quarantined."""

    async def aclose(self) -> None:
        self._finished = True
        raise TimeoutError("simulated close timeout")


class SimulatedChat:
    """One simulated request/response conversation for a single demo call."""

    def __init__(self, scenario: str) -> None:
        if scenario not in SCENARIOS:
            raise ValueError("unknown reliability scenario")
        self.scenario = scenario
        self.calls = 0

    async def completion(self, **params: dict[str, Any]) -> Any:
        self.calls += 1
        attempt = self.calls
        stream = bool(params.get("stream"))
        scenario = self.scenario

        if scenario == "sent_timeout":
            await asyncio.sleep(30)
            raise AssertionError("unreachable")
        if scenario == "auth_stop":
            raise SimulatedStatusError(401)
        if scenario == "attempts_exhausted":
            raise SimulatedStatusError(429)
        if scenario == "recover_429" and attempt == 1:
            raise SimulatedStatusError(429)
        if scenario == "recover_503" and attempt == 1:
            raise SimulatedStatusError(503)
        if scenario == "overload":
            await asyncio.sleep(0.25)

        if not stream:
            text = '{"summary": 42}' if scenario == "schema_reject" else SIMULATED_TEXT
            return SimpleNamespace(
                model=SIMULATED_MODEL,
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content=text, tool_calls=None),
                        finish_reason="stop",
                    )
                ],
                usage=_usage(18, 24),
            )
        if scenario == "cleanup_quarantine":
            return _FailingStream(scenario)
        return _SimulatedStream(scenario)


__all__ = [
    "SCENARIOS",
    "SIMULATED_MODEL",
    "SIMULATED_TEXT",
    "SimulatedChat",
    "SimulatedStatusError",
]
