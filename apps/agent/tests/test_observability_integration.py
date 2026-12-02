"""End-to-end observation over the real ModelService, Executor and Runtime."""

from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

import pytest
from compass_agent.llm.contracts import (
    DecisionOutput,
    GenerationOutput,
    RuntimeFailure,
)
from compass_agent.llm.policy import LogicalPolicy
from compass_agent.llm.runtime import Runtime
from compass_agent.models.service import ModelService
from compass_agent.observability.config import ObservabilityConfig
from compass_agent.observability.runtime import ObservabilityRuntime
from compass_agent.schemas import (
    ChatMessage,
    GenerateInput,
    PlatformScope,
    ProviderCreate,
    TextDeltaEvent,
    TrustedContext,
)
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter


def platform_context(purpose: str = "test") -> TrustedContext:

    return TrustedContext(
        actor_user_id=uuid4(),
        scope=PlatformScope(kind="platform"),
        purpose=purpose,  # type: ignore[arg-type]
    )


def observability(**overrides) -> tuple[ObservabilityRuntime, InMemorySpanExporter]:
    values = {
        "enabled": True,
        "sample_ratio": 1.0,
        "environment": "local",
        "capture_content": False,
        "base_url": "http://127.0.0.1:8104",
        "endpoint": "http://127.0.0.1:8104/api/public/otel/v1/traces",
        "public_key": "pk",
        "secret_key": "sk",
        "instance_id": "instance-test",
    }
    values.update(overrides)
    exporter = InMemorySpanExporter()
    return ObservabilityRuntime(ObservabilityConfig(**values), exporter=exporter), exporter


class RetryAdapter:
    def __init__(self) -> None:
        self.calls = 0

    async def invoke(self, request, session) -> GenerationOutput:
        self.calls += 1
        if self.calls == 1:
            session.resources.mark_not_sent()
            raise RuntimeFailure("model_unavailable_upstream")
        session.resources.mark_sent()
        session.progress.finish_reason = "stop"
        session.progress.normal_eof = True
        return GenerationOutput(text="重试成功")


class StreamingAdapter:
    def __init__(self) -> None:
        self.calls = 0
        self.release = asyncio.Event()

    async def invoke(self, request, session) -> GenerationOutput:
        self.calls += 1
        session.resources.mark_sent()
        for chunk in ("你", "好"):
            session.progress.output = GenerationOutput(text=chunk)
            await session.publish(TextDeltaEvent(call_id=request.context.call_id, text=chunk))
        session.progress.finish_reason = "stop"
        session.progress.normal_eof = True
        return GenerationOutput(text="你好")


class BlockingAdapter:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def invoke(self, request, session) -> GenerationOutput:
        session.resources.mark_sent()
        self.started.set()
        await self.release.wait()
        return GenerationOutput(text="late")


async def make_provider(service: ModelService, alias: str = "Flash") -> UUID:
    saved = await service.create_provider(
        ProviderCreate(
            operation_id=uuid4(),
            catalog_id="deepseek/deepseek-flash",
            api_model="deepseek-flash",
            alias=alias,
            base_url="https://api.deepseek.com",
            api_key="sk-test",
            enabled=True,
            chat_visible=True,
        ),
        platform_context("manage"),
    )
    return saved.provider_id


def input_value() -> GenerateInput:
    return GenerateInput(messages=[ChatMessage(role="user", content="hi")])


class ObservedSpan:
    """Readable view of an exported span with non-optional test surfaces."""

    def __init__(self, span) -> None:
        self.name = span.name
        self.attributes = dict(span.attributes or {})
        self.parent = span.parent
        context = span.get_span_context()
        assert context is not None
        self.context = context


def spans_of(exporter) -> list[ObservedSpan]:
    return [ObservedSpan(span) for span in exporter.get_finished_spans()]


def spans_named(spans: list[ObservedSpan], name: str) -> list[ObservedSpan]:
    return [span for span in spans if span.name == name]


def test_retry_is_one_logical_two_attempts_and_no_double_usage(engine) -> None:
    observer, exporter = observability()
    adapter = RetryAdapter()
    service = ModelService(engine, Runtime({"litellm_chat": adapter}), observability=observer)
    provider_id = asyncio.run(make_provider(service))
    root = observer.begin_request(call_id=uuid4(), purpose="test", streamed=False)
    assert root is not None
    prepared = asyncio.run(
        service.prepare_test(
            provider_id, uuid4(), input_value(), platform_context("test"), observation=root
        )
    )
    response = asyncio.run(service.run(prepared, logical_policy=LogicalPolicy(max_attempts=2)))
    root.finish(status=response.status, error_code=response.error_code)

    assert response.status == "completed"
    assert adapter.calls == 2
    assert response.execution is not None
    assert len(response.execution.attempts) == 2
    assert response.execution.attempts[0].status == "failed"
    assert response.execution.attempts[1].status == "completed"

    spans = spans_of(exporter)
    assert len(spans_named(spans, "compass.logical")) == 1
    assert len(spans_named(spans, "compass.attempt")) == 2
    assert len(spans_named(spans, "compass.wait")) == 2
    assert len(spans_named(spans, "compass.backoff")) == 1
    assert len(spans_named(spans, "compass.finalize")) == 1
    logical = spans_named(spans, "compass.logical")[0]
    assert logical.attributes["langfuse.observation.metadata.attempt_count"] == 2
    assert logical.attributes["langfuse.observation.metadata.status"] == "completed"
    assert "langfuse.observation.usage_details" not in logical.attributes
    attempts = spans_named(spans, "compass.attempt")
    assert attempts[0].parent is not None
    assert attempts[1].parent is not None
    assert attempts[0].parent.span_id == attempts[1].parent.span_id
    assert attempts[0].context.trace_id == attempts[1].context.trace_id
    assert attempts[0].attributes["langfuse.observation.metadata.status"] == "failed"
    assert attempts[1].attributes["langfuse.observation.metadata.status"] == "completed"
    request_span = spans_named(spans, "compass.request")[0]
    assert "langfuse.observation.metadata.known_input_tokens" not in request_span.attributes
    assert request_span.attributes["langfuse.observation.metadata.unknown_usage_attempts"] == 2


def test_streaming_attempt_records_first_visible_and_non_stream_does_not(engine) -> None:
    observer, exporter = observability()
    adapter = StreamingAdapter()
    service = ModelService(engine, Runtime({"litellm_chat": adapter}), observability=observer)
    provider_id = asyncio.run(make_provider(service))
    call_id = uuid4()
    root = observer.begin_request(call_id=call_id, purpose="test", streamed=True)
    assert root is not None

    async def run() -> None:
        prepared = await service.prepare_test(
            provider_id,
            call_id,
            input_value().model_copy(update={"stream": True}),
            platform_context("test"),
            observation=root,
        )
        await service.run(prepared)

    asyncio.run(run())
    root.finish(status="completed")
    attempt = spans_named(spans_of(exporter), "compass.attempt")[0]
    assert attempt.attributes["langfuse.observation.metadata.streamed"] is True
    assert attempt.attributes["langfuse.observation.metadata.first_visible_ms"] >= 0
    assert "langfuse.observation.completion_start_time" in attempt.attributes

    stop_observer, stop_exporter = observability()

    class Plain:
        async def invoke(self, request, session) -> GenerationOutput:
            session.resources.mark_sent()
            session.progress.finish_reason = "stop"
            session.progress.normal_eof = True
            return GenerationOutput(text="plain")

    stop_service = ModelService(
        engine, Runtime({"litellm_chat": Plain()}), observability=stop_observer
    )
    stop_provider = asyncio.run(make_provider(stop_service, alias="Flash2"))
    stop_root = stop_observer.begin_request(call_id=uuid4(), purpose="test", streamed=False)
    assert stop_root is not None
    prepared = asyncio.run(
        stop_service.prepare_test(
            stop_provider, uuid4(), input_value(), platform_context("test"), observation=stop_root
        )
    )
    asyncio.run(stop_service.run(prepared))
    stop_root.finish(status="completed")
    plain_attempt = spans_named(spans_of(stop_exporter), "compass.attempt")[0]
    assert "langfuse.observation.completion_start_time" not in plain_attempt.attributes


def test_cancellation_keeps_trace_and_marks_canceled(engine) -> None:
    observer, exporter = observability()
    adapter = BlockingAdapter()
    service = ModelService(engine, Runtime({"litellm_chat": adapter}), observability=observer)
    provider_id = asyncio.run(make_provider(service))
    root = observer.begin_request(call_id=uuid4(), purpose="test", streamed=False)
    assert root is not None
    prepared = asyncio.run(
        service.prepare_test(
            provider_id, uuid4(), input_value(), platform_context("test"), observation=root
        )
    )

    async def run() -> None:
        task = asyncio.create_task(service.execute(prepared))
        await asyncio.wait_for(adapter.started.wait(), 2.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    root.finish(status="canceled")
    spans = spans_of(exporter)
    attempt = spans_named(spans, "compass.attempt")[0]
    logical = spans_named(spans, "compass.logical")[0]
    assert attempt.attributes["langfuse.observation.metadata.status"] == "canceled"
    assert logical.attributes["langfuse.observation.metadata.status"] == "canceled"
    assert root.headers()["X-Compass-Trace-Id"] == format(attempt.context.trace_id, "032x")


def test_record_write_failure_fails_logical_and_root_not_attempt(engine, monkeypatch) -> None:
    observer, exporter = observability()
    adapter = RetryAdapter()
    adapter.calls = 1  # next invoke succeeds on its first try
    service = ModelService(engine, Runtime({"litellm_chat": adapter}), observability=observer)
    provider_id = asyncio.run(make_provider(service))
    root = observer.begin_request(call_id=uuid4(), purpose="test", streamed=False)
    assert root is not None
    prepared = asyncio.run(
        service.prepare_test(
            provider_id, uuid4(), input_value(), platform_context("test"), observation=root
        )
    )
    monkeypatch.setattr(service._repository, "finish_call", lambda *args, **kwargs: False)
    response = asyncio.run(service.run(prepared))
    root.finish(status=response.status, error_code=response.error_code)
    assert response.status == "failed"
    assert response.error_code == "record_write_failed"
    spans = spans_of(exporter)
    attempt = spans_named(spans, "compass.attempt")[0]
    logical = spans_named(spans, "compass.logical")[0]
    finalize = spans_named(spans, "compass.finalize")[0]
    request_span = spans_named(spans, "compass.request")[0]
    assert attempt.attributes["langfuse.observation.metadata.status"] == "completed"
    assert logical.attributes["langfuse.observation.metadata.status"] == "failed"
    assert logical.attributes["langfuse.observation.metadata.error_code"] == "record_write_failed"
    assert finalize.attributes["langfuse.observation.metadata.recorded"] is False
    assert request_span.attributes["langfuse.observation.metadata.status"] == "failed"
    assert (
        request_span.attributes["langfuse.observation.metadata.error_code"] == "record_write_failed"
    )


def test_decision_attempt_uses_generation_envelope(engine) -> None:
    observer, exporter = observability()

    class DecisionAdapter:
        async def invoke(self, request, session) -> DecisionOutput:
            session.resources.mark_sent()
            session.progress.finish_reason = "stop"
            session.progress.normal_eof = True
            from compass_agent.schemas import DecisionAnswer, OutputValidation

            session.progress.validation = OutputValidation(status="valid", mode="decision")
            return DecisionOutput(answers={"pick": DecisionAnswer(type="noul", noul=0.7)})

    service = ModelService(
        engine,
        Runtime({"litellm_chat": DecisionAdapter(), "systemone_decision": DecisionAdapter()}),
        observability=observer,
    )
    saved = asyncio.run(
        service.create_provider(
            ProviderCreate(
                operation_id=uuid4(),
                catalog_id="typesafe/jev-latest",
                api_model="jev-latest",
                alias="JEV",
                base_url="https://api.typesafe.ai/v1",
                api_key="decision-key",
                enabled=True,
                chat_visible=False,
            ),
            platform_context("manage"),
        )
    )
    from compass_agent.schemas import DecisionInput, DecisionQuestion

    root = observer.begin_request(call_id=uuid4(), purpose="test", streamed=False)
    assert root is not None
    prepared = asyncio.run(
        service.prepare_test(
            saved.provider_id,
            uuid4(),
            DecisionInput(
                state={"sales": 12},
                questions={"pick": DecisionQuestion(type="noul")},
            ),
            platform_context("test"),
            observation=root,
        )
    )
    response = asyncio.run(service.run(prepared))
    assert response.status == "completed"
    span = spans_named(spans_of(exporter), "compass.attempt")[0]
    assert span.attributes["langfuse.observation.type"] == "generation"
    assert span.attributes["langfuse.observation.metadata.stage"] == "test"
