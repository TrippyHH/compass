"""Process-wide observation runtime: SDK lifecycle, status and fixed comparison.

One runtime lives in the FastAPI lifespan. It owns an independent TracerProvider
(never the global one), a bounded BatchSpanProcessor and a local MeterProvider that
feeds the self-diagnostic. Shutdown follows the existing root-task lifecycle and is
bounded; dropping pending spans is an accepted outcome.
"""

from __future__ import annotations

import asyncio
import base64
import os
from collections.abc import Mapping
from typing import Any, cast
from uuid import UUID

from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter
from opentelemetry.trace import SpanKind, Tracer

from compass_agent.schemas import ModelComparison, ObservabilityStatus

from . import fields as registry
from . import propagation
from .config import (
    ObservabilityConfig,
    ObservabilityConfigError,
    load_config,
    traces_endpoint,
)
from .exporter import ExporterCounters, GuardedSpanExporter
from .handles import RequestObservation, _SpanCore
from .summary import (
    LangfuseMetricsClient,
    ObservabilityQueryError,
    ProviderTarget,
    build_comparison,
)

QUEUE_SIZE = 512
EXPORT_BATCH = 64
SCHEDULE_DELAY_MS = 1000
EXPORT_TIMEOUT_MS = 2000
SHUTDOWN_BUDGET_S = 33.0


def config_from_settings(settings: Any) -> ObservabilityConfig:
    return load_config(
        enabled=bool(getattr(settings, "compass_observability_enabled", False)),
        sample_ratio=float(getattr(settings, "compass_observability_sample_ratio", 1.0)),
        environment=str(getattr(settings, "compass_observability_environment", "local")),
        base_url=str(getattr(settings, "compass_langfuse_base_url", "")),
        public_key=str(getattr(settings, "compass_langfuse_public_key", "")),
        secret_key=str(getattr(settings, "compass_langfuse_secret_key", "")),
        capture_content=getattr(settings, "compass_observability_capture_content", None),
        instance_id=str(getattr(settings, "compass_observability_instance_id", "")),
    )


class ObservabilityRuntime:
    def __init__(
        self,
        config: ObservabilityConfig,
        *,
        exporter: SpanExporter | None = None,
        processor: SpanProcessor | None = None,
        use_batch: bool = True,
    ) -> None:
        self.config = config
        self._provider: TracerProvider | None = None
        self._meter: MeterProvider | None = None
        self._reader: InMemoryMetricReader | None = None
        self._tracer: Tracer | None = None
        self.counters = ExporterCounters()
        if not config.recording:
            return
        try:
            self._build(exporter=exporter, processor=processor, use_batch=use_batch)
        except Exception:
            # A malformed SDK assembly must not take the model path down with it.
            self._provider = None
            self._tracer = None

    def _build(
        self,
        *,
        exporter: SpanExporter | None,
        processor: SpanProcessor | None,
        use_batch: bool,
    ) -> None:
        resource = Resource(
            attributes={
                "service.name": self.config.service_name,
                "service.namespace": self.config.service_namespace,
                "service.instance.id": self.config.instance_id,
                "service.version": self.config.service_version,
                "deployment.environment.name": self.config.environment,
            }
        )
        self._reader = InMemoryMetricReader()
        self._meter = MeterProvider(metric_readers=[self._reader], resource=resource)
        provider = TracerProvider(resource=resource, sampler=_sampler(self.config.sample_ratio))
        guarded: SpanExporter
        if exporter is not None:
            guarded = GuardedSpanExporter(
                exporter, capture_content=self.config.capture_content, counters=self.counters
            )
        else:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

            token = base64.b64encode(
                f"{self.config.public_key}:{self.config.secret_key}".encode()
            ).decode("ascii")
            inner = OTLPSpanExporter(
                endpoint=self.config.endpoint,
                headers={"Authorization": f"Basic {token}"},
                timeout=EXPORT_TIMEOUT_MS / 1000,
            )
            guarded = GuardedSpanExporter(
                inner, capture_content=self.config.capture_content, counters=self.counters
            )
        if processor is not None:
            provider.add_span_processor(processor)
        elif exporter is not None or not use_batch:
            provider.add_span_processor(SimpleSpanProcessor(guarded))
        else:
            os.environ.setdefault("OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED", "true")
            provider.add_span_processor(
                BatchSpanProcessor(
                    guarded,
                    max_queue_size=QUEUE_SIZE,
                    schedule_delay_millis=SCHEDULE_DELAY_MS,
                    max_export_batch_size=EXPORT_BATCH,
                    export_timeout_millis=EXPORT_TIMEOUT_MS,
                    meter_provider=self._meter,
                )
            )
        self._provider = provider
        self._tracer = provider.get_tracer(registry.OBSERVATION_SCOPE)

    # -- identity ---------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return self.config.enabled

    @property
    def configured(self) -> bool:
        return self.config.configured

    @property
    def mode(self) -> str:
        return self.config.mode

    @property
    def recording(self) -> bool:
        return self._tracer is not None

    # -- request roots ----------------------------------------------------

    def begin_request(
        self,
        *,
        call_id: UUID | str,
        purpose: str,
        streamed: bool,
        tenant_id: UUID | str | None = None,
        workspace_id: UUID | str | None = None,
        actor_id: UUID | str | None = None,
        simulation: bool = False,
        environment: str | None = None,
        carrier: Mapping[str, str] | None = None,
    ) -> RequestObservation | None:
        tracer = self._tracer
        if tracer is None:
            return None
        try:
            parent = propagation.extract(carrier) if carrier else None
            from opentelemetry.context import Context

            span = tracer.start_span(
                registry.SPAN_REQUEST,
                context=parent if parent is not None else Context(),
                kind=SpanKind.INTERNAL,
            )
            core = _SpanCore(
                tracer=tracer,
                span=span,
                name=registry.SPAN_REQUEST,
                trace=True,
                environment=environment or self.config.environment,
                instance_id=self.config.instance_id,
                mode=self.config.mode,
                capture_content=self.config.capture_content,
            )
            core.set(
                call_id=str(call_id),
                purpose=purpose,
                streamed=streamed,
                stage="request",
                sampled=bool(span.get_span_context().trace_flags.sampled),
                simulation=simulation,
                tenant_id=str(tenant_id) if tenant_id else None,
                workspace_id=str(workspace_id) if workspace_id else None,
                actor_id=str(actor_id) if actor_id else None,
            )
            if simulation:
                core.set(environment="showcase")
            return RequestObservation(core, call_id=str(call_id))
        except Exception:
            return None

    # -- self diagnostic --------------------------------------------------

    def _queue_metrics(self) -> tuple[int, int, int]:
        reader = self._reader
        if reader is None:
            return 0, 0, 0
        try:
            data = reader.get_metrics_data()
        except Exception:
            return 0, 0, 0
        if data is None:
            return 0, 0, 0
        depth = capacity = dropped = 0
        for resource_metrics in getattr(data, "resource_metrics", ()):  # noqa: B007
            for scope in getattr(resource_metrics, "scope_metrics", ()):  # noqa: B007
                for metric in getattr(scope, "metrics", ()):
                    name = getattr(metric, "name", "")
                    points = getattr(getattr(metric, "data", None), "data_points", ())
                    for point in points:
                        value = getattr(point, "value", 0)
                        if name == "otel.sdk.processor.span.queue.size":
                            depth += int(value)
                        elif name == "otel.sdk.processor.span.queue.capacity":
                            capacity += int(value)
                        elif name in {
                            "otel.sdk.processor.span.processed",
                            "otel.sdk.processor.span.processed.count",
                        }:
                            attributes = getattr(point, "attributes", {}) or {}
                            if attributes.get("error.type") in {"queue_full", "already_shutdown"}:
                                dropped += int(value)
        return depth, capacity, dropped

    def status(self) -> ObservabilityStatus:
        _batches, errors, dropped_spans, _dropped_attrs, last_export = self.counters.snapshot()
        depth, capacity, sdk_dropped = self._queue_metrics()
        return ObservabilityStatus(
            enabled=self.config.enabled,
            configured=self.config.configured,
            mode=cast(Any, self.config.mode),
            environment=cast(Any, self.config.environment),
            instance_id=self.config.instance_id,
            service_name=self.config.service_name,
            service_version=self.config.service_version,
            sample_ratio=self.config.sample_ratio,
            queue_depth=depth,
            queue_capacity=capacity,
            dropped_spans=dropped_spans + sdk_dropped,
            export_errors=errors,
            last_export=cast(Any, last_export),
        )

    # -- comparison -------------------------------------------------------

    async def comparison(self, targets: list[ProviderTarget], window: str) -> ModelComparison:
        if not self.config.configured:
            raise ObservabilityQueryError("observation backend is not configured")
        client = LangfuseMetricsClient(
            self.config.base_url,
            self.config.public_key,
            self.config.secret_key,
        )
        return await build_comparison(
            client=client,
            targets=targets,
            window=cast(Any, window),
            sample_ratio=self.config.sample_ratio,
        )

    # -- lifecycle --------------------------------------------------------

    async def shutdown(self, timeout: float = SHUTDOWN_BUDGET_S) -> None:
        provider = self._provider
        meter = self._meter
        self._provider = None
        self._meter = None
        self._tracer = None
        if provider is None:
            return

        def close() -> None:
            try:
                provider.shutdown()
            except Exception:
                pass
            if meter is not None:
                try:
                    meter.shutdown()
                except Exception:
                    pass

        try:
            await asyncio.wait_for(asyncio.to_thread(close), timeout)
        except (TimeoutError, asyncio.CancelledError):
            return


def _sampler(ratio: float) -> Any:
    from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

    return ParentBased(root=TraceIdRatioBased(ratio))


__all__ = [
    "ObservabilityConfigError",
    "ObservabilityRuntime",
    "config_from_settings",
    "traces_endpoint",
]
