"""Compass Worker 进程入口与可恢复 Job 消费循环。"""

import argparse
import asyncio
import importlib
import logging
import os
import signal
import socket
import sys
from typing import cast
from uuid import uuid4

from compass_worker.agent_client import AgentWorkerClient
from compass_worker.consumer import JobConsumer, JobHandler, execute_on_agent

logger = logging.getLogger("compass_worker")


def _load_handler(specification: str | None) -> JobHandler | None:
    """按 module:callable 加载独立执行驱动，不跨 app 导入 Agent 源码。"""
    if not specification:
        return None
    module_name, separator, attribute = specification.partition(":")
    if not separator or not module_name or not attribute:
        raise ValueError("COMPASS_WORKER_HANDLER must use module:callable format")
    handler = getattr(importlib.import_module(module_name), attribute)
    if not callable(handler):
        raise TypeError("configured Worker handler is not callable")
    return cast(JobHandler, handler)


async def serve(handler: JobHandler | None = None) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    signals = (signal.SIGINT, signal.SIGTERM)
    loop_handlers: list[int] = []
    for sig in signals:
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            # Windows event loops lack add_signal_handler; plain handlers still work.
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
        else:
            loop_handlers.append(sig)
    try:
        if handler is None:
            logger.info("Worker lifecycle ready; no execution handler configured")
            await stop.wait()
        else:
            base_url = os.environ.get("AGENT_API_URL", "")
            service_token = os.environ.get("COMPASS_WORKER_SERVICE_TOKEN", "")
            if not base_url or not service_token:
                raise RuntimeError("AGENT_API_URL and COMPASS_WORKER_SERVICE_TOKEN are required")
            worker_id = os.environ.get("COMPASS_WORKER_ID", socket.gethostname())
            boot_id = uuid4().hex
            concurrency = int(os.environ.get("COMPASS_WORKER_CONCURRENCY", "2"))
            client = AgentWorkerClient(base_url, service_token)
            consumer = JobConsumer(
                client,
                handler,
                worker_id=worker_id,
                boot_id=boot_id,
                concurrency=concurrency,
            )
            logger.info("Worker consumer ready: worker=%s boot=%s", worker_id, boot_id)
            try:
                await consumer.run(stop)
            finally:
                await client.close()
    finally:
        for sig in loop_handlers:
            loop.remove_signal_handler(sig)
        logger.info("Worker stopped")


def main() -> None:
    parser = argparse.ArgumentParser(description="Compass background job worker")
    parser.add_argument("--version", action="version", version="compass-worker 0.1.0")
    parser.parse_args()
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(name)s: %(message)s")
    handler = _load_handler(os.environ.get("COMPASS_WORKER_HANDLER"))
    if handler is None and os.environ.get("COMPASS_WORKER_API_ENABLED", "").lower() == "true":
        handler = execute_on_agent
    asyncio.run(serve(handler))
