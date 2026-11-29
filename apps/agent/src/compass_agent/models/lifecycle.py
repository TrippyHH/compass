"""Process-level root task registry used by shutdown.

Long-lived HTTP work (routing and diagnostic streams) is started as a root task and
registered here. Shutdown flips the registry to closing, cancels every registered
root, and waits for them within a bounded budget so no outbound request starts
after close begins.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any


class ServiceClosing(Exception):
    """Raised when a new root task is refused during shutdown."""


class RootTaskRegistry:
    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[Any]] = set()
        self._closing = False

    @property
    def closing(self) -> bool:
        return self._closing

    def start(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        if self._closing:
            raise ServiceClosing()
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def track(self, task: asyncio.Task[Any]) -> asyncio.Task[Any]:
        if self._closing:
            task.cancel()
            raise ServiceClosing()
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def close(self, *, timeout: float = 5.0) -> int:
        self._closing = True
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=timeout)
        return len(tasks)


__all__ = ["RootTaskRegistry", "ServiceClosing"]
