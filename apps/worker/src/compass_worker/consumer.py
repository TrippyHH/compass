"""Worker 的并发领取、租约续约与执行驱动协调。"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from compass_worker.agent_client import AgentWorkerClient, AgentWorkerError, WorkerGrant

logger = logging.getLogger("compass_worker.consumer")
JobHandler = Callable[[WorkerGrant, AgentWorkerClient], Awaitable[dict[str, Any] | None]]


async def execute_on_agent(grant: WorkerGrant, client: AgentWorkerClient) -> None:
    await client.execute(grant)


class JobConsumer:
    """通过 Agent owner API 消费 Job；Worker 不连接 Agent 数据库。"""

    def __init__(
        self,
        client: AgentWorkerClient,
        handler: JobHandler,
        *,
        worker_id: str,
        boot_id: str,
        concurrency: int = 2,
        lease_seconds: float = 15.0,
        poll_interval: float = 0.5,
        shutdown_grace: float = 5.0,
    ) -> None:
        if concurrency < 1:
            raise ValueError("concurrency must be positive")
        if lease_seconds < 3 or lease_seconds > 300:
            raise ValueError("lease_seconds must be between 3 and 300")
        if poll_interval <= 0 or shutdown_grace < 0:
            raise ValueError("poll_interval must be positive and shutdown_grace non-negative")
        self.client = client
        self.handler = handler
        self.worker_id = worker_id
        self.boot_id = boot_id
        self.concurrency = concurrency
        self.lease_seconds = lease_seconds
        self.poll_interval = poll_interval
        self.shutdown_grace = shutdown_grace
        self._active: set[asyncio.Task[None]] = set()

    async def run(self, stop: asyncio.Event) -> None:
        """持续轮询直到收到退出信号，再有界等待活动 Job 收口。"""
        try:
            while not stop.is_set():
                self._active = {task for task in self._active if not task.done()}
                if len(self._active) >= self.concurrency:
                    await self._wait_for_slot(stop)
                    continue
                try:
                    grant = await self.client.claim(self.worker_id, self.boot_id)
                except AgentWorkerError as exc:
                    logger.warning("Agent claim failed (%s); retrying", exc.code)
                    await self._wait(stop, min(self.poll_interval * 2, 5.0))
                    continue
                except Exception:
                    logger.exception("Agent claim failed; retrying")
                    await self._wait(stop, min(self.poll_interval * 2, 5.0))
                    continue
                if grant is None:
                    await self._wait(stop, self.poll_interval)
                    continue
                logger.info(
                    "Claimed run %s attempt %s epoch %s",
                    grant.run_id,
                    grant.attempt_no,
                    grant.epoch,
                )
                task = asyncio.create_task(self._run_one(grant))
                self._active.add(task)
        finally:
            await self._drain()

    async def _run_one(self, grant: WorkerGrant) -> None:
        heartbeat = asyncio.create_task(self._heartbeat(grant))

        async def execute() -> dict[str, Any] | None:
            result = self.handler(grant, self.client)
            if not inspect.isawaitable(result):
                raise TypeError("Worker handler must return an awaitable result")
            return await result

        execution = asyncio.create_task(execute())
        try:
            done, _ = await asyncio.wait(
                {heartbeat, execution}, return_when=asyncio.FIRST_COMPLETED
            )
            if heartbeat in done:
                # 续租停止或执行权冲突时立即取消执行，禁止旧 Worker 继续发起副作用。
                heartbeat.result()
                raise RuntimeError("Worker heartbeat stopped unexpectedly")
            result = execution.result()
            try:
                if result is not None:
                    await self.client.finish(grant, result)
            except AgentWorkerError as exc:
                logger.warning("Run %s finish rejected (%s)", grant.run_id, exc.code)
                return
            logger.info("Finished run %s", grant.run_id)
        except asyncio.CancelledError:
            raise
        except AgentWorkerError as exc:
            # 旧 Lease 不再有效；不可尝试提交结果，后续由新 epoch 接管。
            logger.warning("Run %s lost its lease (%s)", grant.run_id, exc.code)
        except Exception:
            # 不确定的执行结果不标记成功或失败；让数据库租约过期后由新 Attempt 接管。
            logger.exception(
                "Run %s execution failed; lease will expire for recovery", grant.run_id
            )
        finally:
            for task in (heartbeat, execution):
                if not task.done():
                    task.cancel()
            await asyncio.gather(heartbeat, execution, return_exceptions=True)

    async def _heartbeat(self, grant: WorkerGrant) -> None:
        interval = self.lease_seconds / 3
        while True:
            await asyncio.sleep(interval)
            await self.client.heartbeat(grant)

    async def _wait_for_slot(self, stop: asyncio.Event) -> None:
        if not self._active:
            await self._wait(stop, self.poll_interval)
            return
        waiter = asyncio.create_task(stop.wait())
        done, pending = await asyncio.wait(
            {*self._active, waiter}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            if task is waiter:
                task.cancel()
        await asyncio.gather(waiter, return_exceptions=True)
        for task in done:
            if task is not waiter:
                # _run_one logs its own failures; retrieve any unexpected task exception.
                try:
                    task.result()
                except asyncio.CancelledError:
                    pass
                except Exception:
                    logger.exception("Unexpected Worker task failure")

    async def _wait(self, stop: asyncio.Event, timeout: float) -> None:
        try:
            await asyncio.wait_for(stop.wait(), timeout=timeout)
        except TimeoutError:
            pass

    async def _drain(self) -> None:
        if not self._active:
            return
        _, pending = await asyncio.wait(self._active, timeout=self.shutdown_grace)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
