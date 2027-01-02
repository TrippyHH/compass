"""在真实持租与模型帧恢复路径上核对异步观测。"""

import asyncio
from uuid import uuid4

import httpx
from compass_agent.memory.client import MemoryClientScope, MemoryServiceClient
from cryptography.fernet import Fernet

from tests.test_database_tools_integration import targets as targets
from tests.test_l27_acceptance_integration import Replay, advance, replica, tool
from tests.test_l28_runtime_integration import FINISH
from tests.test_l32_integration import memory_case as memory_case
from tests.test_l32_integration import submit


def test_preload_survives_durable_turns(memory_case):
    engine, actor = memory_case

    async def scenario():
        async with replica(engine, Fernet.generate_key().decode(), distributed=True) as runtime:
            settings = runtime.store.source_settings
            scope = MemoryClientScope.from_context(actor)
            client = MemoryServiceClient(
                scope, settings.memory_api_url, settings.memory_internal_token
            )
            saved = await client.save(
                uuid4(), memory_type="user_preference", content="我负责华东区"
            )
            model = Replay(
                runtime, (tool("memory_search", "regions", query="华东区"),), FINISH, "先看华东区。"
            )
            run = await advance(runtime, submit(runtime, actor, "分析负责区域经营情况"), model)
            assert run.status == "completed"
            assert "我负责华东区" in str(model.requests[0][1].messages)
            # 最后一轮会重建客户端。观测必须和已发给模型的输入一致。
            if runtime.memory_tasks:
                await asyncio.gather(*runtime.memory_tasks)
            async with httpx.AsyncClient(trust_env=False) as http:
                response = await http.get(
                    f"{client.url}/internal/v1/memory/ops/trace/runs/{run.id}",
                    headers={
                        "X-Compass-Tenant-Id": scope.tenant,
                        "X-Compass-Workspace-Id": scope.workspace,
                        "X-Compass-User-Id": scope.user,
                        "X-Compass-Internal-Token": client.token,
                        "X-Compass-Memory-Role": "workspace_admin",
                    },
                )
            response.raise_for_status()
            events = {row["stage"]: row for row in response.json()["events"]}
            assert saved["id"] in events["preload"]["payload_json"]["hit_ids"]
            assert saved["id"] in events["search"]["payload_json"]["hit_ids"]
            assert events["search"]["payload_json"]["channel_hits"]["exact"] == 1
            assert "我负责华东区" not in response.text

    asyncio.run(scenario())
