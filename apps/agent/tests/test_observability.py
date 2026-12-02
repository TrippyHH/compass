"""Observation boundaries: safe fields, sampling, propagation, export guard and cost."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import uuid4

import httpx
import pytest
from compass_agent.llm.contracts import GenerationOutput, RuntimeResult
from compass_agent.observability.config import (
    ObservabilityConfig,
    ObservabilityConfigError,
    traces_endpoint,
)
from compass_agent.observability.content import capture_input
from compass_agent.observability.exporter import GuardedSpanExporter
from compass_agent.observability.propagation import extract, inject
from compass_agent.observability.runtime import ObservabilityRuntime
from compass_agent.observability.summary import (
    LangfuseMetricsClient,
    ObservabilityQueryError,
    ProviderTarget,
    build_comparison,
)
from compass_agent.schemas import (
    AttemptSummary,
    ChatMessage,
    ExecutionSummary,
    GenerateInput,
    ModelUsage,
    OutputValidation,
)
from opentelemetry.context import Context
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import (
    NonRecordingSpan,
    SpanContext,
    TraceFlags,
    TraceState,
    set_span_in_context,
)

TRACE_RE = re.compile(r"^[0-9a-f]{32}$")


def config(**overrides) -> ObservabilityConfig:
    values = {
        "enabled": True,
        "sample_ratio": 1.0,
        "environment": "local",
        "capture_content": False,
        "base_url": "http://127.0.0.1:8104",
        "endpoint": "http://127.0.0.1:8104/api/public/otel/v1/traces",
        "public_key": "pk",
        "secret_key": "sk",
        "instance_id": "instance-a",
    }
    values.update(overrides)
    return ObservabilityConfig(**values)


def runtime(**overrides) -> tuple[ObservabilityRuntime, InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    return ObservabilityRuntime(config(**overrides), exporter=exporter), exporter


def result(
    *,
    status: str = "completed",
    usage: ModelUsage | None = None,
    sent: bool = True,
    output: GenerationOutput | None = None,
) -> RuntimeResult:
    return RuntimeResult(
        call_id=uuid4(),
        provider_id=uuid4(),
        config_version=1,
        binding_version=1,
        requested_model="deepseek-flash",
        status=status,  # type: ignore[arg-type]
        duration_ms=12,
        output=output or GenerationOutput(text="答案"),
        usage=usage or ModelUsage(input_tokens=10, output_tokens=5),
        validation=OutputValidation(),
        upstream_sent=sent,
        upstream_outcome_unknown=False,
        cleanup_confirmed=True,
    )


def summary(attempt_usage: ModelUsage) -> ExecutionSummary:
    return ExecutionSummary(
        max_attempts=1,
        queue_wait_ms=3,
        stop_reason="completed",
        attempts=[
            AttemptSummary(
                attempt_id=uuid4(),
                number=1,
                provider_id=uuid4(),
                config_version=1,
                binding_version=1,
                started_at=datetime.now(UTC),
                duration_ms=12,
                status="completed",
                sent=True,
                cleanup_confirmed=True,
                usage=attempt_usage,
            )
        ],
    )


class ObservedSpan:
    """Readable view of an exported span with non-optional test surfaces."""

    def __init__(self, span) -> None:
        self.name = span.name
        self.attributes = dict(span.attributes or {})
        self.parent = span.parent
        self.events = tuple(span.events or ())
        context = span.get_span_context()
        assert context is not None
        self.context = context


def exported(store) -> list[ObservedSpan]:
    return [ObservedSpan(span) for span in store.get_finished_spans()]


def by_name(spans: list[ObservedSpan], name: str) -> list[ObservedSpan]:
    return [span for span in spans if span.name == name]


def test_trace_headers_and_span_tree() -> None:
    observer, exporter = runtime()
    root = observer.begin_request(
        call_id=uuid4(),
        purpose="chat",
        streamed=True,
        tenant_id=uuid4(),
        workspace_id=uuid4(),
        actor_id=uuid4(),
    )
    assert root is not None
    headers = root.headers()
    assert TRACE_RE.match(headers["X-Compass-Trace-Id"])
    assert headers["X-Compass-Trace-Sampled"] == "1"
    logical = root.logical(stage="inference", call_id=str(uuid4()), purpose="chat")
    assert logical is not None
    logical.bind_model(model="deepseek-flash", config_version=1, binding_version=1, streamed=True)
    attempt = logical.attempt(
        attempt_id=str(uuid4()),
        number=1,
        provider_id=str(uuid4()),
        model="deepseek-flash",
        requested_model="deepseek-flash",
        config_version=1,
        binding_version=1,
        streamed=True,
    )
    assert attempt is not None
    attempt.mark_first_visible()
    attempt.record_cost(0.001, source="sdk_callback")
    attempt.finish(
        result(), input_value=GenerateInput(messages=[ChatMessage(role="user", content="问题")])
    )
    final = summary(ModelUsage(input_tokens=10, output_tokens=5))
    logical.finish(status="completed", summary=final, recorded=True)
    root.finish(status="completed")

    spans = exported(exporter)
    names = [span.name for span in spans]
    assert names == ["compass.attempt", "compass.logical", "compass.request"]
    request_span = by_name(spans, "compass.request")[0]
    assert request_span.parent is None
    assert request_span.context.trace_id == int(headers["X-Compass-Trace-Id"], 16)
    assert request_span.attributes["langfuse.trace.name"] == "compass.request"
    assert request_span.attributes["langfuse.trace.metadata.call_id"] == root.call_id
    assert request_span.attributes["langfuse.observation.metadata.status"] == "completed"
    assert request_span.attributes["langfuse.observation.metadata.environment"] == "local"
    assert request_span.attributes["langfuse.observation.metadata.instance_id"] == "instance-a"
    logical_span = by_name(spans, "compass.logical")[0]
    attempt_span = by_name(spans, "compass.attempt")[0]
    assert logical_span.parent is not None
    assert attempt_span.parent is not None
    assert attempt_span.attributes["langfuse.observation.metadata.instance_id"] == "instance-a"
    assert attempt_span.attributes["langfuse.observation.metadata.environment"] == "local"


def test_attempt_generation_usage_completion_and_cost() -> None:
    observer, exporter = runtime()
    root = observer.begin_request(call_id=uuid4(), purpose="chat", streamed=True)
    assert root is not None
    logical = root.logical(stage="inference", call_id=str(uuid4()))
    assert logical is not None
    attempt = logical.attempt(
        attempt_id=str(uuid4()),
        number=1,
        provider_id=str(uuid4()),
        model="deepseek-flash",
        requested_model="deepseek-flash",
        config_version=1,
        binding_version=1,
        streamed=True,
    )
    assert attempt is not None
    attempt.mark_first_visible()
    attempt.record_cost(0.0025, source="sdk_callback")
    attempt.finish(
        result(), input_value=GenerateInput(messages=[ChatMessage(role="user", content="hi")])
    )
    root.finish(status="completed")
    span = by_name(exported(exporter), "compass.attempt")[0]
    assert span.attributes["langfuse.observation.type"] == "generation"
    assert span.attributes["langfuse.observation.metadata.usage_complete"] is True
    assert span.attributes["langfuse.observation.metadata.cost_state"] == "complete_estimate"
    assert json.loads(span.attributes["langfuse.observation.usage_details"]) == {
        "input": 10,
        "output": 5,
    }
    assert json.loads(span.attributes["langfuse.observation.cost_details"]) == {"total": 0.0025}
    assert span.attributes["langfuse.observation.model.name"] == "deepseek-flash"
    assert "langfuse.observation.completion_start_time" in span.attributes
    assert span.attributes["langfuse.observation.metadata.first_visible_ms"] >= 0


def test_unknown_cost_and_usage_are_not_zero() -> None:
    observer, exporter = runtime()
    root = observer.begin_request(call_id=uuid4(), purpose="test", streamed=False)
    assert root is not None
    logical = root.logical(stage="test", call_id=str(uuid4()), purpose="test")
    assert logical is not None
    attempt = logical.attempt(
        attempt_id=str(uuid4()),
        number=1,
        provider_id=str(uuid4()),
        model="unknown-model",
        requested_model="unknown-model",
        config_version=1,
        binding_version=1,
        streamed=False,
    )
    assert attempt is not None
    attempt.finish(
        result(usage=ModelUsage(input_tokens=None, output_tokens=None)),
        input_value=GenerateInput(messages=[ChatMessage(role="user", content="hi")]),
    )
    root.finish(status="completed")
    span = by_name(exported(exporter), "compass.attempt")[0]
    assert span.attributes["langfuse.observation.metadata.usage_complete"] is False
    assert span.attributes["langfuse.observation.metadata.cost_state"] == "unknown"
    assert "langfuse.observation.usage_details" not in span.attributes
    assert "langfuse.observation.cost_details" not in span.attributes
    assert "langfuse.observation.model.name" not in span.attributes


def test_capture_content_redacts_credentials_and_truncates() -> None:
    secret = "sk-abcdef1234567890"
    value = GenerateInput(
        messages=[ChatMessage(role="user", content=f"SELECT 1 -- {secret} " + "x" * 20_000)],
        output_format="text",
    )
    preview = capture_input(value)
    assert preview is not None
    assert secret not in preview
    assert "[redacted]" in preview
    assert preview.endswith("[truncated]")
    assert len(preview.encode("utf-8")) <= 16 * 1024 + len("\n[truncated]")

    observer, exporter = runtime(capture_content=True)
    root = observer.begin_request(call_id=uuid4(), purpose="chat", streamed=False)
    assert root is not None
    logical = root.logical(stage="inference", call_id=str(uuid4()))
    assert logical is not None
    attempt = logical.attempt(
        attempt_id=str(uuid4()),
        number=1,
        provider_id=str(uuid4()),
        model="m",
        requested_model="m",
        config_version=1,
        binding_version=1,
        streamed=False,
    )
    assert attempt is not None
    attempt.finish(
        result(output=GenerationOutput(text=f"answer {secret}")),
        input_value=value,
        capture_content=True,
    )
    span = by_name(exported(exporter), "compass.attempt")[0]
    captured_input = str(span.attributes["langfuse.observation.input"])
    captured_output = str(span.attributes["langfuse.observation.output"])
    assert secret not in captured_input
    assert secret not in captured_output
    assert "[redacted]" in captured_output


def test_capture_disabled_never_exports_content() -> None:
    observer, exporter = runtime(capture_content=False)
    root = observer.begin_request(call_id=uuid4(), purpose="chat", streamed=False)
    assert root is not None
    logical = root.logical(stage="inference", call_id=str(uuid4()))
    assert logical is not None
    attempt = logical.attempt(
        attempt_id=str(uuid4()),
        number=1,
        provider_id=str(uuid4()),
        model="m",
        requested_model="m",
        config_version=1,
        binding_version=1,
        streamed=False,
    )
    assert attempt is not None
    attempt.finish(
        result(),
        input_value=GenerateInput(messages=[ChatMessage(role="user", content="sentinel-body")]),
    )
    span = by_name(exported(exporter), "compass.attempt")[0]
    assert "langfuse.observation.input" not in span.attributes
    assert "langfuse.observation.output" not in span.attributes


def test_guarded_exporter_drops_unregistered_fields_events_and_tracestate() -> None:
    store = InMemorySpanExporter()
    guarded = GuardedSpanExporter(store, capture_content=False)
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(guarded))
    tracer = provider.get_tracer("compass.observability")
    parent_context = SpanContext(
        trace_id=7,
        span_id=9,
        is_remote=False,
        trace_flags=TraceFlags(1),
        trace_state=TraceState([("vendor", "value")]),
    )
    span = tracer.start_span(
        "compass.attempt",
        context=set_span_in_context(NonRecordingSpan(parent_context), Context()),
    )
    span.set_attribute("langfuse.observation.metadata.status", "completed")
    span.set_attribute("langfuse.observation.metadata.unknown_field", "leak")
    span.set_attribute("compass.secret", "leak")
    span.set_attribute("exception.type", "Leak")
    span.add_event("exception", {"exception.message": "boom"})
    span.end()
    other_scope = provider.get_tracer("other.scope")
    extra = other_scope.start_span("compass.request")
    extra.end()
    spans = exported(store)
    assert [item.name for item in spans] == ["compass.attempt"]
    exported_span = spans[0]
    assert exported_span.attributes["langfuse.observation.metadata.status"] == "completed"
    assert "compass.secret" not in exported_span.attributes
    assert "exception.type" not in exported_span.attributes
    assert "langfuse.observation.metadata.unknown_field" not in exported_span.attributes
    assert exported_span.events == ()
    assert exported_span.parent is not None
    assert exported_span.parent.trace_state.to_header() == ""
    assert exported_span.context.trace_state.to_header() == ""


def test_propagation_rejects_malformed_context_and_ignores_baggage() -> None:
    valid = {
        "traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
        "tracestate": "vendor=value",
        "baggage": "tenant=evil",
    }
    context = extract(valid)
    assert context is not None
    span = NonRecordingSpan(
        SpanContext(
            trace_id=int("4bf92f3577b34da6a3ce929d0e0e4736", 16),
            span_id=int("00f067aa0ba902b7", 16),
            is_remote=True,
            trace_flags=TraceFlags(1),
        )
    )
    carrier = inject(span)
    assert carrier["traceparent"] == valid["traceparent"]

    for bad in (
        {"traceparent": "00-00000000000000000000000000000000-00f067aa0ba902b7-01"},
        {"traceparent": "01-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"},
        {"traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-0000000000000000-01"},
        {"traceparent": "junk"},
    ):
        assert extract(bad) is None


def test_parent_based_sampling_inherits_trusted_remote_decision() -> None:
    observer, exporter = runtime(sample_ratio=0.0)
    lineage = {"traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"}
    root = observer.begin_request(call_id=uuid4(), purpose="chat", streamed=False, carrier=lineage)
    assert root is not None
    assert root.sampled is True
    assert root.headers()["X-Compass-Trace-Sampled"] == "1"
    root.finish(status="completed")
    spans = exported(exporter)
    assert len(spans) == 1
    assert spans[0].context.trace_id == int("4bf92f3577b34da6a3ce929d0e0e4736", 16)

    unsampled, unsampled_exporter = runtime(sample_ratio=0.0)
    local = unsampled.begin_request(call_id=uuid4(), purpose="chat", streamed=False)
    assert local is not None
    assert local.headers()["X-Compass-Trace-Sampled"] == "0"
    assert TRACE_RE.match(local.headers()["X-Compass-Trace-Id"])
    assert local.headers()["X-Compass-Trace-Id"] != "0" * 32
    local.finish(status="completed")
    assert exported(unsampled_exporter) == []

    invalid, invalid_exporter = runtime(sample_ratio=1.0)
    fresh = invalid.begin_request(
        call_id=uuid4(),
        purpose="chat",
        streamed=False,
        carrier={"traceparent": "junk"},
    )
    assert fresh is not None
    fresh.finish(status="completed")
    assert len(exported(invalid_exporter)) == 1


def test_status_reports_modes_and_export_result() -> None:
    disabled = ObservabilityRuntime(config(enabled=False))
    status = disabled.status()
    assert status.mode == "disabled"
    assert status.enabled is False
    assert status.queue_capacity == 0
    assert status.last_export == "never"

    unconfigured = ObservabilityRuntime(config(endpoint="", public_key="", secret_key=""))
    status = unconfigured.status()
    assert status.mode == "unconfigured"
    assert status.configured is False

    observer, _ = runtime()
    root = observer.begin_request(call_id=uuid4(), purpose="chat", streamed=False)
    assert root is not None
    root.finish(status="completed")
    status = observer.status()
    assert status.enabled is True
    assert status.configured is True
    assert status.mode == "metadata"
    assert status.last_export == "success"


def test_exporter_failure_is_counted_and_never_raised() -> None:
    class FailingExporter(SpanExporter):
        def export(self, spans):  # type: ignore[no-untyped-def]
            raise RuntimeError("backend down")

        def shutdown(self) -> None:
            return None

    guarded = GuardedSpanExporter(FailingExporter(), capture_content=False)
    provider = TracerProvider()
    tracer = provider.get_tracer("compass.observability")
    span = tracer.start_span("compass.request")
    span.end()
    result = guarded.export([cast(ReadableSpan, span)])
    assert result is SpanExportResult.FAILURE
    batches, errors, _dropped, _attrs, last = guarded.counters.snapshot()
    assert batches == 1
    assert errors == 1
    assert last == "failure"


def test_shutdown_is_bounded_and_idempotent() -> None:
    observer, _exporter = runtime()
    asyncio.run(observer.shutdown(timeout=2.0))
    assert observer.recording is False
    asyncio.run(observer.shutdown(timeout=2.0))
    disabled = ObservabilityRuntime(config(enabled=False))
    asyncio.run(disabled.shutdown(timeout=1.0))


def test_showcase_root_marks_simulation_and_environment() -> None:
    observer, exporter = runtime()
    root = observer.begin_request(call_id=uuid4(), purpose="manage", streamed=True, simulation=True)
    assert root is not None
    root.finish(status="completed")
    span = exported(exporter)[0]
    assert span.attributes["langfuse.observation.metadata.environment"] == "showcase"
    assert span.attributes["langfuse.observation.metadata.simulation"] is True


def test_partial_known_usage_and_callback_cost_priority() -> None:
    observer, exporter = runtime()
    root = observer.begin_request(call_id=uuid4(), purpose="chat", streamed=True)
    assert root is not None
    logical = root.logical(stage="inference", call_id=str(uuid4()))
    assert logical is not None
    attempt = logical.attempt(
        attempt_id=str(uuid4()),
        number=1,
        provider_id=str(uuid4()),
        model="m",
        requested_model="m",
        config_version=1,
        binding_version=1,
        streamed=True,
    )
    assert attempt is not None
    attempt.record_cost(0.01, source="sdk_local")
    asyncio.run(attempt.success_callback({"response_cost": 0.02}))
    attempt.finish(result(usage=ModelUsage(input_tokens=10, output_tokens=5)))
    unknown = ModelUsage()
    summary = ExecutionSummary(
        max_attempts=2,
        queue_wait_ms=0,
        stop_reason="attempts_exhausted",
        attempts=[
            AttemptSummary(
                attempt_id=uuid4(),
                number=1,
                provider_id=uuid4(),
                config_version=1,
                binding_version=1,
                started_at=datetime.now(UTC),
                duration_ms=5,
                status="completed",
                sent=True,
                cleanup_confirmed=True,
                usage=ModelUsage(input_tokens=10, output_tokens=5),
            ),
            AttemptSummary(
                attempt_id=uuid4(),
                number=2,
                provider_id=uuid4(),
                config_version=1,
                binding_version=1,
                started_at=datetime.now(UTC),
                duration_ms=5,
                status="failed",
                sent=True,
                cleanup_confirmed=True,
                usage=unknown,
            ),
        ],
    )
    logical.finish(status="failed", summary=summary, recorded=True)
    root.finish(status="failed")
    spans = exported(exporter)
    attempt_span = by_name(spans, "compass.attempt")[0]
    assert json.loads(attempt_span.attributes["langfuse.observation.cost_details"]) == {
        "total": 0.02
    }
    assert attempt_span.attributes["langfuse.observation.metadata.cost_source"] == "sdk_callback"
    logical_span = by_name(spans, "compass.logical")[0]
    request_span = by_name(spans, "compass.request")[0]
    for span in (logical_span, request_span):
        assert span.attributes["langfuse.observation.metadata.known_input_tokens"] == 10
        assert span.attributes["langfuse.observation.metadata.unknown_usage_attempts"] == 1
        assert span.attributes["langfuse.observation.metadata.usage_complete"] is False


def test_endpoint_validation_blocks_non_local_http() -> None:
    assert traces_endpoint("http://127.0.0.1:8104") == (
        "http://127.0.0.1:8104/api/public/otel/v1/traces"
    )
    assert traces_endpoint("http://langfuse-web:3000") == (
        "http://langfuse-web:3000/api/public/otel/v1/traces"
    )
    for value in (
        "http://example.com",
        "https://user:pass@example.com",
        "https://example.com?x=1",
        "ftp://127.0.0.1",
        "https://example.com/path",
    ):
        with pytest.raises(ObservabilityConfigError):
            traces_endpoint(value)


# -- fixed comparison ------------------------------------------------------


def comparison_transport(mode: str = "complete") -> httpx.MockTransport:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        query = json.loads(request.url.params["query"])
        assert query["view"] == "observations"
        assert query["metrics"]
        values: dict[str, str] = {}
        for item in query["filters"]:
            if item["type"] == "stringObject":
                values[str(item["key"])] = str(item["value"])
            else:
                values[str(item["column"])] = str(item["value"])
        if mode == "fail" and values.get("status") == "failed":
            return httpx.Response(503, json={"message": "down"})
        if values.get("name") == "compass.attempt":
            if values.get("usage_complete") == "false":
                return httpx.Response(200, json={"data": [{"count_count": 1}]})
            if values.get("cost_state") == "unknown":
                return httpx.Response(200, json={"data": [{"count_count": 2}]})
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "count_count": 8,
                            "sum_inputTokens": 1000,
                            "sum_outputTokens": 200,
                            "sum_totalCost": 0.05,
                        }
                    ]
                },
            )
        counts = {"completed": 6, "failed": 2, "canceled": 1, "incomplete": 1}
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "count_count": counts[values["status"]],
                        "avg_latency": 1000.0,
                    }
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    transport.calls = calls  # type: ignore[attr-defined]
    return transport


def test_fixed_comparison_uses_fourteen_queries_and_latency_in_ms() -> None:
    transport = comparison_transport()
    client = LangfuseMetricsClient("http://127.0.0.1:8104", "pk", "sk", transport=transport)
    providers = [
        ProviderTarget(provider_id=uuid4(), model="deepseek-flash"),
        ProviderTarget(provider_id=uuid4(), model="deepseek-pro"),
    ]
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    comparison = asyncio.run(
        build_comparison(
            client=client,
            targets=providers,
            window="24h",
            sample_ratio=1.0,
            now=now,
        )
    )
    assert len(transport.calls) == 14  # type: ignore[attr-defined]
    assert comparison.environment == "local"
    assert comparison.from_timestamp == now - timedelta(hours=24)
    assert comparison.to_timestamp == now
    # Unknown usage and cost samples make the fixed report explicitly partial.
    assert comparison.data_state == "partial"
    first = comparison.rows[0]
    assert first.provider_id == providers[0].provider_id
    assert first.logical_count == 10
    assert first.completed == 6
    assert first.success_rate == pytest.approx(0.6)
    assert first.mean_duration_ms == pytest.approx(1000.0)
    assert first.attempt_count == 8
    assert first.known_input_tokens == 1000
    assert first.known_output_tokens == 200
    assert first.known_estimated_usd == pytest.approx(0.05)
    assert first.unknown_usage_attempts == 1
    assert first.unknown_cost_attempts == 2
    assert first.data_state == "partial"

    filters = json.loads(transport.calls[0].url.params["query"])["filters"]  # type: ignore[attr-defined]
    assert any(
        item.get("column") == "environment" and item.get("value") == "local" for item in filters
    )
    assert any(item.get("key") == "provider_id" for item in filters)
    assert any(item.get("key") == "model" for item in filters)
    assert any(item.get("key") == "stage" and item.get("value") == "inference" for item in filters)


def test_empty_count_rows_are_zero_but_success_rate_stays_null() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"data": []}))
    client = LangfuseMetricsClient("http://127.0.0.1:8104", "pk", "sk", transport=transport)
    comparison = asyncio.run(
        build_comparison(
            client=client,
            targets=[ProviderTarget(provider_id=uuid4(), model="m")],
            window="7d",
            sample_ratio=0.5,
        )
    )
    row = comparison.rows[0]
    assert row.logical_count == 0
    assert row.attempt_count == 0
    assert row.success_rate is None
    assert row.mean_duration_ms is None
    assert row.unknown_usage_attempts == 0
    assert row.unknown_cost_attempts == 0
    assert row.known_estimated_usd is None
    assert row.data_state == "complete"


def test_zero_cost_sum_with_unknown_attempt_is_not_reported_as_free() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        query = json.loads(request.url.params["query"])
        values: dict[str, str] = {}
        for item in query["filters"]:
            if item["type"] == "stringObject":
                values[str(item["key"])] = str(item["value"])
            else:
                values[str(item["column"])] = str(item["value"])
        if values.get("name") == "compass.attempt":
            if values.get("cost_state") == "unknown":
                return httpx.Response(200, json={"data": [{"count_count": 1}]})
            if values.get("usage_complete") == "false":
                return httpx.Response(200, json={"data": [{"count_count": 0}]})
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "count_count": 1,
                            "sum_inputTokens": 10,
                            "sum_outputTokens": 5,
                            "sum_totalCost": 0,
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={"data": [{"count_count": 1, "avg_latency": 10.0}]},
        )

    client = LangfuseMetricsClient(
        "http://127.0.0.1:8104", "pk", "sk", transport=httpx.MockTransport(handler)
    )
    comparison = asyncio.run(
        build_comparison(
            client=client,
            targets=[ProviderTarget(provider_id=uuid4(), model="m")],
            window="1h",
            sample_ratio=1.0,
        )
    )
    row = comparison.rows[0]
    assert row.known_input_tokens == 10
    assert row.known_estimated_usd is None
    assert row.unknown_cost_attempts == 1
    assert row.data_state == "partial"


def test_comparison_failure_never_invents_success_or_zero() -> None:
    transport = comparison_transport(mode="fail")
    client = LangfuseMetricsClient("http://127.0.0.1:8104", "pk", "sk", transport=transport)
    comparison = asyncio.run(
        build_comparison(
            client=client,
            targets=[ProviderTarget(provider_id=uuid4(), model="m")],
            window="1h",
            sample_ratio=0.0,
        )
    )
    row = comparison.rows[0]
    assert row.data_state == "unavailable"
    assert row.logical_count is None
    assert row.success_rate is None
    assert row.known_estimated_usd is None
    assert comparison.data_state == "unavailable"


def test_unconfigured_runtime_raises_typed_query_error() -> None:
    observer = ObservabilityRuntime(config(enabled=True, endpoint="", public_key="", secret_key=""))
    with pytest.raises(ObservabilityQueryError):
        asyncio.run(observer.comparison([], "24h"))
