import asyncio
import base64
import os
from uuid import uuid4

import pytest
from compass_agent.schemas import TenantScope, TrustedContext
from compass_agent.tools.artifacts import ArtifactStore
from compass_agent.tools.contracts import ToolInvocation
from compass_agent.tools.sandbox import OpenSandboxPython

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Zl1sAAAAASUVORK5CYII="
)


def invocation() -> ToolInvocation:
    return ToolInvocation(
        run_id=uuid4(),
        step_id=uuid4(),
        tool_call_id="sandbox-test",
        context=TrustedContext(
            actor_user_id=uuid4(),
            scope=TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4()),
            purpose="chat",
        ),
        control=None,
        budget=None,
        artifacts=ArtifactStore(),
    )


@pytest.mark.skipif(
    os.environ.get("COMPASS_SANDBOX_TEST") != "1",
    reason="requires a running OpenSandbox server and Docker",
)
def test_sandbox_executes_python_and_registers_png() -> None:
    encoded = base64.b64encode(PNG).decode()
    code = (
        "import base64\n"
        "from pathlib import Path\n"
        'result = {"sum": sum(data["values"])}\n'
        "Path('/workspace/output/chart.png').write_bytes("
        f"base64.b64decode('{encoded}'))\n"
    )

    async def scenario():
        runner = OpenSandboxPython(domain="localhost:8080", image="python:3.12", timeout_seconds=30)
        outcome = await runner.run({"code": code, "data": {"values": [2, 3, 5]}}, invocation())
        assert outcome.status == "ok"
        assert outcome.data["result"] == {"sum": 10}
        assert len(outcome.artifacts) == 1
        assert outcome.artifacts[0].size == len(PNG)

    if os.name == "nt":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(scenario())
