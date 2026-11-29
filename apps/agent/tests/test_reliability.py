import asyncio
import base64
import json
from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from compass_agent.main import app
from compass_agent.reliability.service import ReliabilityService
from compass_agent.schemas import (
    PlatformScope,
    ReliabilityRunRequest,
    TenantScope,
    TrustedContext,
)
from fastapi.testclient import TestClient

TOKEN = "agent-test-service-token"


def _headers(context: TrustedContext) -> dict[str, str]:
    raw = context.model_dump_json().encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return {"Authorization": f"Bearer {TOKEN}", "X-Compass-Context": encoded}


def platform_headers() -> dict[str, str]:
    return _headers(
        TrustedContext(actor_user_id=uuid4(), scope=PlatformScope(kind="platform"), purpose="test")
    )


def tenant_headers() -> dict[str, str]:
    return _headers(
        TrustedContext(
            actor_user_id=uuid4(),
            scope=TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4()),
            purpose="chat",
        )
    )


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def _sse_events(lines: Iterator[str]) -> list[dict]:
    events: list[dict] = []
    data: list[str] = []
    for line in lines:
        if line == "":
            if data:
                events.append(json.loads("\n".join(data)))
                data = []
            continue
        if line.startswith("data:"):
            data.append(line[5:].lstrip())
    return events


def test_catalog_requires_platform_admin(client: TestClient) -> None:
    denied = client.get("/v1/models/reliability/scenarios", headers=tenant_headers())
    assert denied.status_code == 403
    allowed = client.get("/v1/models/reliability/scenarios", headers=platform_headers())
    assert allowed.status_code == 200
    payload = allowed.json()
    assert len(payload["items"]) == 11
    assert payload["max_calls"] == 20
    assert payload["max_seconds"] == 20
    assert payload["running"] is False
    assert {item["id"] for item in payload["items"]} >= {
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
    }


def test_invalid_scenario_is_rejected_before_streaming(client: TestClient) -> None:
    response = client.post(
        "/v1/models/reliability/runs",
        headers=platform_headers(),
        json={"call_id": str(uuid4()), "scenario": "free_address"},
    )
    assert response.status_code == 422


def test_recovering_scenario_streams_start_progress_and_final(client: TestClient) -> None:
    call_id = str(uuid4())
    with client.stream(
        "POST",
        "/v1/models/reliability/runs",
        headers=platform_headers(),
        json={"call_id": call_id, "scenario": "recover_429"},
    ) as response:
        assert response.status_code == 200
        events = _sse_events(response.iter_lines())

    assert events[0]["type"] == "start"
    assert events[0]["scenario"] == "recover_429"
    assert any(event["type"] == "progress" for event in events)
    final = events[-1]
    assert final["type"] == "final"
    report = final["report"]
    assert report["simulation"] is True
    assert report["scenario"] == "recover_429"
    assert report["status"] == "completed"
    assert len(report["calls"]) == 1
    call = report["calls"][0]
    assert [attempt["number"] for attempt in call["attempts"]] == [1, 2]
    assert call["attempts"][0]["status"] == "failed"
    assert call["attempts"][1]["status"] == "completed"
    assert call["submitted"] is True
    assert call["usage"].get("input_tokens") is None
    assert len(report["submitted_answers"]) == 1


def test_each_scenario_runs_without_real_vendor_or_records(client: TestClient) -> None:
    for scenario in (
        "normal",
        "recover_503",
        "attempts_exhausted",
        "auth_stop",
        "sent_timeout",
        "stream_interrupted",
        "schema_reject",
        "overload",
        "cleanup_quarantine",
    ):
        call_id = str(uuid4())
        with client.stream(
            "POST",
            "/v1/models/reliability/runs",
            headers=platform_headers(),
            json={"call_id": call_id, "scenario": scenario},
        ) as response:
            events = _sse_events(response.iter_lines())
        assert events[-1]["type"] == "final", scenario
        report = events[-1]["report"]
        assert report["scenario"] == scenario
        assert report["status"] == "completed"
        assert report["capacity"]["peak_inflight"] <= (5 if scenario == "overload" else 4)
        assert report["capacity"]["peak_active"] <= report["capacity"]["capacity"]
        if scenario == "overload":
            assert sum(1 for call in report["calls"] if call["status"] == "failed") >= 1
        if scenario == "cleanup_quarantine":
            assert report["capacity"]["quarantined"] == 2
            assert report["capacity"]["remaining"] == 0
            assert all(call["submitted"] is False for call in report["calls"])


def test_one_run_at_a_time_and_stop_cancels_children() -> None:
    async def scenario():
        service = ReliabilityService()
        first = service.begin(ReliabilityRunRequest(call_id=uuid4(), scenario="cancel"))
        with pytest.raises(Exception) as conflict:
            service.begin(ReliabilityRunRequest(call_id=uuid4(), scenario="normal"))
        assert "演示" in str(conflict.value)

        events = []

        async def emit(event):
            events.append(event)

        task = asyncio.create_task(service.execute(first, emit))
        await asyncio.sleep(0.3)
        assert service.stop(first.call_id) is True
        report = await task
        return report

    report = asyncio.run(scenario())
    assert report.status == "canceled"
    assert report.calls and report.calls[0].status == "canceled"
    assert report.capacity.remaining == report.capacity.capacity


def test_shutdown_cancels_the_active_demo_and_releases_the_slot() -> None:
    async def scenario():
        service = ReliabilityService()
        active = service.begin(ReliabilityRunRequest(call_id=uuid4(), scenario="cancel"))
        events = []

        async def emit(event):
            events.append(event)

        task = asyncio.create_task(service.execute(active, emit))
        await asyncio.sleep(0.2)
        await service.shutdown()
        report = await asyncio.wait_for(task, 2)
        return report, service.catalog()

    report, catalog = asyncio.run(scenario())
    assert report.status == "canceled"
    assert report.calls and report.calls[0].status == "canceled"
    assert catalog.running is False


def test_cancel_unknown_run_is_not_found(client: TestClient) -> None:
    response = client.post(
        f"/v1/models/reliability/runs/{uuid4()}/cancel",
        headers=platform_headers(),
    )
    assert response.status_code == 404


def test_route_is_absent_for_tenant_scope(client: TestClient) -> None:
    response = client.post(
        "/v1/models/reliability/runs",
        headers=tenant_headers(),
        json={"call_id": str(uuid4()), "scenario": "normal"},
    )
    assert response.status_code == 403


def test_report_call_id_matches_request(client: TestClient) -> None:
    call_id = UUID(str(uuid4()))
    with client.stream(
        "POST",
        "/v1/models/reliability/runs",
        headers=platform_headers(),
        json={"call_id": str(call_id), "scenario": "auth_stop"},
    ) as response:
        events = _sse_events(response.iter_lines())
    assert events[0]["call_id"] == str(call_id)
    assert events[-1]["report"]["call_id"] == str(call_id)
