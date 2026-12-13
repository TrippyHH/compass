"""进程内 Run 生命周期：所有者、活动阶段与唯一终态。

关键不变量：`request_stop` 和 `commit` 都在同一个事件循环片段内完成、内部不
await，因此“取消接口”和“Run 主任务”不可能同时决定同一个 Run 的结果。
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal, TypeVar
from uuid import UUID, uuid4

from compass_agent.schemas import (
    RunCanceled,
    RunCleanupUnconfirmed,
    RunFailed,
)

RUN_DEADLINE_SECONDS = 180.0
CLEANUP_SECONDS = 8.0

StopReason = Literal["user", "disconnect", "shutdown"]


@dataclass(frozen=True, slots=True)
class OwnerKey:
    """一个 Run 的可信发起主体；取消请求必须与三项完全一致。"""

    actor_user_id: UUID
    tenant_id: UUID
    workspace_id: UUID

    def matches(self, other: OwnerKey) -> bool:
        return self == other


@dataclass(frozen=True, slots=True)
class TerminalRunSummary:
    """Run 结束后保留的轻量摘要，供迟到的取消请求返回 already_terminal。"""

    run_id: UUID
    owner: OwnerKey
    status: Literal["completed", "failed", "canceled", "cleanup_unconfirmed", "handoff", "waiting"]
    expires_at: float


class RunStopped(Exception):
    """Run 不能再启动新阶段：已受理停止，或已超过总期限。"""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class RunCapacityExceeded(Exception):
    pass


class ExecutionTimeout(Exception):
    """单次模型或工具执行超过配置上限；与用户取消、总期限都区分。"""


T = TypeVar("T")


class RunControl:
    """单个 Run 的唯一状态所有者：阶段、期限、活动任务和终态。

    同一对象由 `RunRegistry` 注册；执行器只通过 `perform/commit` 推进，取消
    接口只调用 `request_stop`，不会直接写终态。
    """

    def __init__(
        self,
        *,
        owner: OwnerKey,
        run_id: UUID | None = None,
        deadline_seconds: float | None = RUN_DEADLINE_SECONDS,
        before_dispatch: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.id = run_id or uuid4()
        self.owner = owner
        self._before_dispatch = before_dispatch
        self.created_at = time.monotonic()
        # None 表示不限制总期限；单次模型/工具仍受执行超时约束。
        self.deadline_at = (
            None if deadline_seconds is None else self.created_at + max(1.0, deadline_seconds)
        )
        self.phase: Literal["running", "stopping", "finished"] = "running"
        self.stop_reason: StopReason | None = None
        self.cleanup_confirmed = True
        self._active: asyncio.Task[Any] | None = None
        self._terminal: Any | None = None

    @property
    def terminal(self) -> Any | None:
        return self._terminal

    def expired(self) -> bool:
        return self.deadline_at is not None and time.monotonic() >= self.deadline_at

    def remaining_seconds(self) -> float:
        if self.deadline_at is None:
            return float("inf")
        return max(0.0, self.deadline_at - time.monotonic())

    def request_stop(self, reason: StopReason) -> bool:
        """受理停止；重复调用复用同一次清理。

        返回 False 表示 Run 已结束；返回 True 表示本次是首次受理或已在停止中。
        函数内部不 await，确保与 runner 的 `commit` 不会交错。
        """

        if self.phase == "finished":
            return False
        if self.phase == "stopping":
            return True
        self.phase = "stopping"
        self.stop_reason = reason
        task = self._active
        if task is not None and not task.done():
            task.cancel()
        return True

    def ensure(self) -> None:
        """派发前检查：未停止且未超期，否则抛出 `RunStopped`。"""

        if self.phase != "running":
            raise RunStopped(self.stop_reason or "user")
        if self.expired():
            raise RunStopped("deadline")

    async def perform(self, factory: Callable[[], Awaitable[T]], timeout: float | None = None) -> T:
        """在派发前检查通过后执行一个活动阶段（模型调用或工具查询）。

        当前阶段会被登记为 `_active`，取消接口据此取消唯一的在途任务。显式
        `timeout` 表示“单次执行超时”：先取消内部任务并消费取消异常，再抛出
        `ExecutionTimeout`，不把它记为用户的 `disconnect`。
        """

        self.ensure()
        if self._before_dispatch is not None:
            await self._before_dispatch()
            self.ensure()
        task = asyncio.ensure_future(factory())
        self._active = task
        try:
            if timeout is None:
                return await task
            done, _ = await asyncio.wait({task}, timeout=max(0.01, timeout))
            if not done:
                task.cancel()
                # 有界等待清理；即使底层忽略取消也不能无限拖住执行超时。
                try:
                    await asyncio.wait_for(
                        asyncio.gather(task, return_exceptions=True), timeout=1.0
                    )
                except TimeoutError:
                    pass
                raise ExecutionTimeout()
            return task.result()
        except asyncio.CancelledError:
            if not task.done():
                task.cancel()
            if self.stop_reason is None and self.phase == "running":
                # The host canceled the task without a recorded reason.
                self.phase = "stopping"
                self.stop_reason = "disconnect"
            raise
        finally:
            if self._active is task:
                self._active = None

    def mark_cleanup(self, confirmed: bool) -> None:
        if not confirmed:
            self.cleanup_confirmed = False

    def commit(self, completed: Any) -> Any:
        """写唯一终态；停止、超期和清理未确认优先于候选成功结果。

        重复调用返回首次写入的终态，保证页面和取消回执看到同一个结果。
        """

        if self._terminal is not None:
            return self._terminal
        if not self.cleanup_confirmed:
            result: Any = RunCleanupUnconfirmed(message="执行资源清理未确认，已隔离对应连接。")
        elif self.stop_reason is not None:
            result = RunCanceled(reason=self.stop_reason, message="本次分析已终止。")
        elif self.expired():
            result = RunFailed(error_code="run_timeout", message="本次分析已超过执行期限。")
        elif self.phase == "stopping":
            # A stop was accepted without a concrete reason; treat it as the user.
            result = RunCanceled(reason="user", message="本次分析已终止。")
        else:
            result = completed
        self.phase = "finished"
        self._terminal = result
        return result

    def abandon(self, error_code: str, message: str = "") -> Any:
        return self.commit(RunFailed(error_code=error_code, message=message))


class RunRegistry:
    """有界进程索引：活动 Run 控制对象 + 短期终态摘要。

    活动上限由 `max_active` 控制（超出返回 429）；终态摘要用于支持 Run 结束
    后的取消查询，按 TTL 与容量淘汰。
    """

    def __init__(
        self,
        *,
        max_active: int = 8,
        terminal_ttl_s: float = 300.0,
        max_terminal: int = 128,
    ) -> None:
        self.max_active = max_active
        self.terminal_ttl_s = terminal_ttl_s
        self.max_terminal = max_terminal
        self._active: dict[UUID, RunControl] = {}
        self._terminal: OrderedDict[UUID, TerminalRunSummary] = OrderedDict()
        self._closed = False

    @property
    def active_count(self) -> int:
        return len(self._active)

    @property
    def closed(self) -> bool:
        return self._closed

    def register(
        self, owner: OwnerKey, *, deadline_seconds: float | None = RUN_DEADLINE_SECONDS
    ) -> RunControl:
        self._prune()
        if self._closed or len(self._active) >= self.max_active:
            raise RunCapacityExceeded()
        control = RunControl(owner=owner, deadline_seconds=deadline_seconds)
        self._active[control.id] = control
        return control

    def lookup(self, run_id: UUID) -> RunControl | None:
        return self._active.get(run_id)

    def summary(self, run_id: UUID) -> TerminalRunSummary | None:
        self._prune()
        return self._terminal.get(run_id)

    def finish(self, control: RunControl) -> None:
        self._active.pop(control.id, None)
        terminal = control.terminal
        if terminal is None:
            return
        status = getattr(terminal, "status", "failed")
        now = time.monotonic()
        self._terminal[control.id] = TerminalRunSummary(
            run_id=control.id,
            owner=control.owner,
            status=status,  # type: ignore[arg-type]
            expires_at=now + self.terminal_ttl_s,
        )
        self._terminal.move_to_end(control.id)
        while len(self._terminal) > self.max_terminal:
            self._terminal.popitem(last=False)

    async def close(self) -> None:
        """进程关闭时停止接收新 Run，并给活动 Run 一个有界清理窗口。"""

        self._closed = True
        pending = list(self._active.values())
        for control in pending:
            control.request_stop("shutdown")
        deadline = time.monotonic() + CLEANUP_SECONDS
        while time.monotonic() < deadline and any(
            control.phase != "finished" for control in pending
        ):
            await asyncio.sleep(0.05)

    def _prune(self) -> None:
        # 终态摘要按插入顺序保存，过期项总在队首，因此从队首淘汰即可。
        now = time.monotonic()
        while self._terminal:
            _, summary = next(iter(self._terminal.items()))
            if summary.expires_at > now:
                break
            self._terminal.popitem(last=False)
