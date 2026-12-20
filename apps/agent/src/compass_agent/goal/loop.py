"""目标续轮与副本健康检查相互独立。"""

import asyncio
import logging

from compass_agent.goal.controller import tick

logger = logging.getLogger(__name__)


async def goal_loop(runtime):
    while not runtime.closing:
        if runtime.owner_healthy and runtime.store.ready and runtime.store.scheduler:
            try:
                await asyncio.to_thread(tick, runtime.store)
            except Exception:
                # 单轮故障可重试，不能把共享的消费副本置为不可用。
                logger.exception("goal.tick_failed")
        await asyncio.sleep(1)
