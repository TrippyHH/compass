import json
from uuid import uuid4

import httpx
import pytest
from compass_worker.agent_client import AgentWorkerClient, AgentWorkerError


@pytest.mark.anyio
async def test_worker_client_sends_service_auth_and_fenced_payload() -> None:
    job_id = uuid4()
    run_id = uuid4()
    attempt_id = uuid4()
    request_id = uuid4()
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/claim"):
            return httpx.Response(
                200,
                json={
                    "grant": {
                        "job_id": str(job_id),
                        "run_id": str(run_id),
                        "tenant_id": str(uuid4()),
                        "worker_id": "worker-a",
                        "boot_id": "boot-a",
                        "lease_token": "x" * 48,
                        "epoch": 3,
                        "attempt_id": str(attempt_id),
                        "attempt_no": 3,
                        "lease_expires_at": "2026-12-08T12:00:15Z",
                        "request_id": str(request_id),
                        "question": "查看经营表现",
                        "input_payload": {"selection": {"mode": "auto"}},
                        "trusted_context": {"purpose": "chat"},
                        "checkpoint": {"schema_version": 1, "step": 2},
                        "checkpoint_version": 2,
                    }
                },
            )
        if request.url.path.endswith("/advance"):
            return httpx.Response(200, json={"seq": 9, "checkpoint_version": 3})
        return httpx.Response(200, json={"lease_expires_at": "2026-12-08T12:00:30Z"})

    client = AgentWorkerClient(
        "http://agent.local",
        "worker-secret",
        transport=httpx.MockTransport(handler),
    )
    try:
        grant = await client.claim("worker-a", "boot-a")
        assert grant is not None
        assert grant.job_id == job_id
        assert grant.checkpoint_version == 2
        assert grant.trusted_context["purpose"] == "chat"
        assert await client.heartbeat(grant) == "2026-12-08T12:00:30Z"
        assert await client.advance(
            grant,
            event={"type": "step.started", "index": 3},
            checkpoint={"schema_version": 1, "step": 3},
            expected_checkpoint_version=2,
        ) == (9, 3)
    finally:
        await client.close()

    assert all(item.headers["authorization"] == "Bearer worker-secret" for item in seen)
    payload = json.loads(seen[2].content)
    assert payload["expected_checkpoint_version"] == 2
    assert payload["epoch"] == 3
    assert payload["lease_token"] == "x" * 48


@pytest.mark.anyio
async def test_worker_client_surfaces_lost_lease_as_typed_error() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"error": {"code": "conflict"}})

    client = AgentWorkerClient(
        "http://agent.local",
        "worker-secret",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(AgentWorkerError, match="409") as error:
            await client.claim("worker-a", "boot-a")
        assert error.value.code == "conflict"
    finally:
        await client.close()
