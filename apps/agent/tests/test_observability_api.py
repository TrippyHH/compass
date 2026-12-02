"""HTTP observation contract: headers, status and the fixed comparison guard."""

from __future__ import annotations

import base64
import json
import re
from typing import Literal
from uuid import uuid4

import pytest
from compass_agent.llm.contracts import GenerationOutput
from compass_agent.llm.runtime import Runtime
from compass_agent.main import app
from compass_agent.models.service import ModelService
from compass_agent.observability.config import ObservabilityConfig
from compass_agent.observability.runtime import ObservabilityRuntime
from compass_agent.schemas import (
    PlatformScope,
    TenantScope,
    TextDeltaEvent,
    TrustedContext,
)
from compass_agent.settings import get_settings
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

TRACE_RE = re.compile(r"^[0-9a-f]{32}$")
TOKEN = "agent-test-service-token"


class StreamingAdapter:
    async def invoke(self, request, session) -> GenerationOutput:
        session.resources.mark_sent()
        if getattr(request.input, "output_format", "text") == "schema":
            text = '{"category_id":"business_channel","scene_id":"SC-02"}'
            session.progress.output = GenerationOutput(text=text)
            from compass_agent.schemas import OutputValidation

            session.progress.validation = OutputValidation(status="valid", mode="schema")
            session.progress.finish_reason = "stop"
            session.progress.normal_eof = True
            return GenerationOutput(text=text)
        text = ""
        for chunk in ("你", "好"):
            text += chunk
            session.progress.output = GenerationOutput(text=text)
            await session.publish(TextDeltaEvent(call_id=request.context.call_id, text=chunk))
        session.progress.finish_reason = "stop"
        session.progress.normal_eof = True
        return GenerationOutput(text=text)


def observer() -> tuple[ObservabilityRuntime, InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    runtime = ObservabilityRuntime(
        ObservabilityConfig(
            enabled=True,
            sample_ratio=1.0,
            environment="local",
            capture_content=False,
            base_url="http://127.0.0.1:8104",
            endpoint="http://127.0.0.1:8104/api/public/otel/v1/traces",
            public_key="pk",
            secret_key="sk",
            instance_id="api-instance",
        ),
        exporter=exporter,
    )
    return runtime, exporter


def context_headers(context: TrustedContext) -> dict[str, str]:
    raw = json.dumps(json.loads(context.model_dump_json()), separators=(",", ":")).encode()
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return {"Authorization": f"Bearer {TOKEN}", "X-Compass-Context": encoded}


def platform_headers(purpose: Literal["manage", "test", "chat", "module_read"] = "manage"):
    return context_headers(
        TrustedContext(actor_user_id=uuid4(), scope=PlatformScope(kind="platform"), purpose=purpose)
    )


def tenant_headers(purpose: Literal["manage", "test", "chat", "module_read"] = "chat"):
    return context_headers(
        TrustedContext(
            actor_user_id=uuid4(),
            scope=TenantScope(kind="tenant", tenant_id=uuid4(), workspace_id=uuid4()),
            purpose=purpose,
        )
    )


def flash_payload(provider_id: str | None = None) -> dict:
    return {
        "operation_id": str(uuid4()),
        "catalog_id": "deepseek/deepseek-flash",
        "api_model": "deepseek-flash",
        "alias": f"Flash-{uuid4().hex[:6]}",
        "base_url": "https://api.deepseek.com",
        "api_key": "sk-flash",
        "enabled": True,
        "chat_visible": True,
    }


def configure_flash(monkeypatch, provider_id: str) -> None:
    monkeypatch.setenv("COMPASS_ROUTING_MODE", "flash_only")
    monkeypatch.setenv("COMPASS_ROUTING_FLASH_PROVIDER_ID", provider_id)
    get_settings.cache_clear()


@pytest.fixture
def observed(engine):
    runtime, exporter = observer()
    service = ModelService(
        engine, Runtime({"litellm_chat": StreamingAdapter()}), observability=runtime
    )
    previous_service = app.state.model_service
    previous_observation = getattr(app.state, "observability", None)
    app.state.model_service = service
    app.state.observability = runtime
    try:
        with TestClient(app) as client:
            client.exporter = exporter  # type: ignore[attr-defined]
            yield client
    finally:
        app.state.model_service = previous_service
        app.state.observability = previous_observation


def test_chat_response_carries_trace_headers_and_emits_root(observed, monkeypatch) -> None:
    client = observed
    created = client.post(
        "/v1/models/providers", headers=platform_headers("manage"), json=flash_payload()
    )
    assert created.status_code == 201
    configure_flash(monkeypatch, created.json()["provider_id"])
    response = client.post(
        "/v1/models/calls",
        headers=tenant_headers("chat"),
        json={
            "call_id": str(uuid4()),
            "main_model": {"mode": "auto"},
            "input": {"messages": [{"role": "user", "content": "hi"}], "stream": False},
        },
    )
    assert response.status_code == 200
    trace_id = response.headers.get("X-Compass-Trace-Id")
    assert trace_id and TRACE_RE.match(trace_id)
    assert response.headers.get("X-Compass-Trace-Sampled") == "1"
    spans = client.exporter.get_finished_spans()
    names = [span.name for span in spans]
    assert "compass.request" in names
    assert "compass.logical" in names
    assert "compass.attempt" in names
    request_span = next(span for span in spans if span.name == "compass.request")
    assert request_span.attributes["langfuse.observation.metadata.purpose"] == "chat"
    assert request_span.attributes["langfuse.observation.metadata.sampled"] is True
    assert request_span.attributes["langfuse.observation.metadata.status"] == "completed"
    assert request_span.attributes["langfuse.trace.metadata.call_id"] == response.json()["call_id"]
    assert request_span.get_span_context().trace_id == int(trace_id, 16)


def test_streaming_chat_carries_headers_and_completes_trace(observed, monkeypatch) -> None:
    client = observed
    created = client.post(
        "/v1/models/providers", headers=platform_headers("manage"), json=flash_payload()
    )
    assert created.status_code == 201
    configure_flash(monkeypatch, created.json()["provider_id"])
    with client.stream(
        "POST",
        "/v1/models/calls",
        headers=tenant_headers("chat"),
        json={
            "call_id": str(uuid4()),
            "main_model": {"mode": "auto"},
            "input": {"messages": [{"role": "user", "content": "hi"}], "stream": True},
        },
    ) as response:
        assert response.status_code == 200
        trace_id = response.headers.get("X-Compass-Trace-Id")
        assert trace_id and TRACE_RE.match(trace_id)
        assert response.headers.get("X-Compass-Trace-Sampled") == "1"
        body = "".join(response.iter_text())
    assert "event" not in body or body.startswith("data:")
    assert '"text_delta"' in body
    spans = client.exporter.get_finished_spans()
    request_span = next(span for span in spans if span.name == "compass.request")
    assert request_span.attributes["langfuse.observation.metadata.streamed"] is True
    assert request_span.attributes["langfuse.observation.metadata.first_visible_ms"] >= 0


def test_observation_status_is_platform_only_and_no_store(observed) -> None:
    client = observed
    response = client.get("/v1/models/observability", headers=platform_headers("manage"))
    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is True
    assert body["configured"] is True
    assert body["mode"] == "metadata"
    assert body["instance_id"] == "api-instance"
    assert body["sample_ratio"] == 1.0
    assert body["queue_depth"] >= 0
    assert body["queue_capacity"] >= 0
    assert body["last_export"] in {"never", "success", "failure"}
    assert response.headers["Cache-Control"] == "private, no-store"

    test_scope = client.get("/v1/models/observability", headers=platform_headers("test"))
    assert test_scope.status_code == 403

    forbidden = client.get("/v1/models/observability", headers=tenant_headers("chat"))
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "forbidden"
    assert "pk" not in forbidden.text and "sk" not in forbidden.text


def test_observation_status_unconfigured(engine) -> None:
    unconfigured = ObservabilityRuntime(
        ObservabilityConfig(enabled=True, base_url="", public_key="", secret_key="")
    )
    previous = getattr(app.state, "observability", None)
    app.state.observability = unconfigured
    try:
        with TestClient(app) as client:
            response = client.get("/v1/models/observability", headers=platform_headers("manage"))
            assert response.status_code == 200
            assert response.json()["mode"] == "unconfigured"
            assert response.json()["enabled"] is True
            assert response.json()["configured"] is False
    finally:
        app.state.observability = previous


def test_summary_rejects_non_fixed_inputs(observed) -> None:
    client = observed
    provider_id = str(uuid4())
    headers = platform_headers("manage")
    same = client.get(
        f"/v1/models/observability/summary?provider_ids={provider_id}&provider_ids={provider_id}",
        headers=headers,
    )
    assert same.status_code == 422
    one = client.get(
        f"/v1/models/observability/summary?provider_ids={provider_id}", headers=headers
    )
    assert one.status_code == 422
    bad_window = client.get(
        f"/v1/models/observability/summary?provider_ids={provider_id}&provider_ids={uuid4()}&window=30d",
        headers=headers,
    )
    assert bad_window.status_code == 422


def test_summary_unavailable_when_not_configured(engine) -> None:
    unconfigured = ObservabilityRuntime(
        ObservabilityConfig(enabled=True, base_url="", public_key="", secret_key="")
    )
    previous = getattr(app.state, "observability", None)
    app.state.observability = unconfigured
    try:
        with TestClient(app) as client:
            response = client.get(
                f"/v1/models/observability/summary?provider_ids={uuid4()}&provider_ids={uuid4()}&window=1h",
                headers=platform_headers("manage"),
            )
            assert response.status_code == 503
            assert response.json()["error"]["code"] == "observability_unavailable"
    finally:
        app.state.observability = previous
