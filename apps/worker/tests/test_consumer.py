import asyncio
from uuid import uuid4

import httpx
import pytest
from compass_worker.agent_client import AgentWorkerClient, WorkerGrant
from compass_worker.consumer import JobConsumer


@pytest.mark.anyio
async def test_consumer_claims_job_renews_and_finishes_it() -> None:
    stop = asyncio.Event()
    run_id = uuid4()
    job_id = uuid4()
    request_id = uuid4()
    attempt_id = uuid4()
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path.endswith("/claim"):
            if seen.count(request.url.path) > 1:
                return httpx.Response(200, json={"grant": None})
            return httpx.Response(
                200,
                json={
                    "grant": {
                        "job_id": str(job_id),
                        "run_id": str(run_id),
                        "tenant_id": str(uuid4()),
                        "worker_id": "worker-test",
                        "boot_id": "boot-test",
                        "lease_token": "x" * 48,
                        "epoch": 1,
                        "attempt_id": str(attempt_id),
                        "attempt_no": 1,
                        "lease_expires_at": "2026-12-08T12:00:15Z",
                        "request_id": str(request_id),
                        "question": "读取经营分析",
                        "input_payload": {"selection": {"mode": "auto"}},
                        "trusted_context": {"purpose": "chat"},
                        "checkpoint": None,
                        "checkpoint_version": 0,
                    }
                },
            )
        if request.url.path.endswith("/finish"):
            stop.set()
            return httpx.Response(200, json={"accepted": True})
        return httpx.Response(200, json={"lease_expires_at": "2026-12-08T12:00:30Z"})

    client = AgentWorkerClient(
        "http://agent.local", "worker-secret", transport=httpx.MockTransport(handler)
    )
    calls: list[WorkerGrant] = []

    async def execute(grant, _client):
        calls.append(grant)
        return {"status": "completed", "final_answer": "完成"}

    consumer = JobConsumer(
        client,
        execute,
        worker_id="worker-test",
        boot_id="boot-test",
        lease_seconds=3,
        poll_interval=0.01,
        shutdown_grace=1,
    )
    try:
        await asyncio.wait_for(consumer.run(stop), timeout=2)
    finally:
        await client.close()

    assert len(calls) == 1
    assert calls[0].run_id == run_id
    assert any(path.endswith("/finish") for path in seen)


@pytest.mark.anyio
async def test_consumer_cancels_execution_when_heartbeat_loses_lease() -> None:
    run_id = uuid4()
    grant = WorkerGrant(
        job_id=uuid4(),
        run_id=run_id,
        worker_id="worker-test",
        boot_id="boot-test",
        lease_token="x" * 48,
        epoch=2,
        attempt_id=uuid4(),
        attempt_no=2,
        lease_expires_at="2026-12-08T12:00:15Z",
        request_id=uuid4(),
        question="继续检查",
        input_payload={},
        trusted_context={},
        checkpoint=None,
        checkpoint_version=0,
    )
    execution_cancelled = asyncio.Event()

    def transport(_: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"error": {"code": "conflict"}})

    client = AgentWorkerClient(
        "http://agent.local", "worker-secret", transport=httpx.MockTransport(transport)
    )

    async def execute(_grant, _client):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            execution_cancelled.set()
            raise
        return {"status": "completed"}

    consumer = JobConsumer(
        client,
        execute,
        worker_id="worker-test",
        boot_id="boot-test",
        lease_seconds=3,
        poll_interval=0.01,
    )
    try:
        await asyncio.wait_for(consumer._run_one(grant), timeout=2)
    finally:
        await client.close()

    assert execution_cancelled.is_set()
