"""Exporter guard: the last place where span content is verified.

Every batch passes through the same allow list used when the span was built, so an
unregistered attribute, an exception event, a link or vendor tracestate text can
never reach the OTLP HTTP exporter. Failures only update this process's counters;
they never raise into the model path.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import cast

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.sdk.util.instrumentation import InstrumentationScope
from opentelemetry.trace import Link, SpanContext, SpanKind, Status, TraceFlags, TraceState
from opentelemetry.util.types import AttributeValue

from .fields import (
    MAX_ATTRIBUTES,
    OBSERVATION_SCOPE,
    SPAN_NAMES,
    sanitize_attributes,
)

type ExportState = str  # "never" | "success" | "failure"


@dataclass(slots=True)
class ExporterCounters:
    batches: int = 0
    errors: int = 0
    dropped_spans: int = 0
    dropped_attributes: int = 0
    last_export: ExportState = "never"
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def record_success(self) -> None:
        with self._lock:
            self.batches += 1
            self.last_export = "success"

    def record_failure(self) -> None:
        with self._lock:
            self.batches += 1
            self.errors += 1
            self.last_export = "failure"

    def drop_span(self) -> None:
        with self._lock:
            self.dropped_spans += 1

    def drop_attribute(self, count: int) -> None:
        with self._lock:
            self.dropped_attributes += count

    def snapshot(self) -> tuple[int, int, int, int, ExportState]:
        with self._lock:
            return (
                self.batches,
                self.errors,
                self.dropped_spans,
                self.dropped_attributes,
                self.last_export,
            )


@dataclass(frozen=True, slots=True)
class _SafeSpan:
    """ReadableSpan surface consumed by the OTLP encoder, with no vendor context."""

    name: str
    kind: SpanKind
    parent: SpanContext | None
    start_time: int
    end_time: int
    attributes: Mapping[str, AttributeValue]
    events: Sequence[Event]
    links: Sequence[Link]
    status: Status
    resource: Resource
    instrumentation_scope: InstrumentationScope
    dropped_attributes: int = 0
    dropped_events: int = 0
    dropped_links: int = 0
    _context: SpanContext | None = None

    def get_span_context(self) -> SpanContext:
        assert self._context is not None
        return self._context


def _safe_context(context: SpanContext, *, is_remote: bool = False) -> SpanContext:
    return SpanContext(
        trace_id=context.trace_id,
        span_id=context.span_id,
        is_remote=is_remote,
        trace_flags=TraceFlags(int(context.trace_flags) & 0xFF),
        trace_state=TraceState(),
    )


def _guard_span(span: ReadableSpan, *, capture_content: bool) -> _SafeSpan | None:
    context = span.get_span_context()
    if context is None:
        return None
    scope = span.instrumentation_scope
    if scope is None or scope.name != OBSERVATION_SCOPE:
        return None
    if span.name not in SPAN_NAMES:
        return None
    attributes, dropped = sanitize_attributes(
        span.attributes or {}, capture_content=capture_content
    )
    if len(attributes) > MAX_ATTRIBUTES:
        dropped += len(attributes) - MAX_ATTRIBUTES
        for key in list(attributes)[MAX_ATTRIBUTES:]:
            attributes.pop(key, None)
    parent = span.parent
    safe_parent = _safe_context(parent, is_remote=parent.is_remote) if parent is not None else None
    return _SafeSpan(
        name=span.name,
        kind=span.kind,
        parent=safe_parent,
        start_time=int(span.start_time or 0),
        end_time=int(span.end_time or 0),
        attributes=attributes,
        events=(),
        links=(),
        status=span.status,
        resource=span.resource,
        instrumentation_scope=scope,
        dropped_attributes=max(span.dropped_attributes, 0) + dropped,
        dropped_events=len(span.events or ()),
        dropped_links=len(span.links or ()),
        _context=_safe_context(context),
    )


class GuardedSpanExporter(SpanExporter):
    def __init__(
        self,
        inner: SpanExporter,
        *,
        capture_content: bool,
        counters: ExporterCounters | None = None,
    ) -> None:
        self._inner = inner
        self._capture_content = capture_content
        self.counters = counters or ExporterCounters()

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        guarded: list[ReadableSpan] = []
        dropped = 0
        for span in spans:
            try:
                safe = _guard_span(span, capture_content=self._capture_content)
            except Exception:
                safe = None
            if safe is None:
                dropped += 1
                continue
            self.counters.drop_attribute(safe.dropped_attributes)
            guarded.append(cast("ReadableSpan", safe))
        if dropped:
            self.counters.drop_span()
        if not guarded:
            self.counters.record_success()
            return SpanExportResult.SUCCESS
        try:
            result = self._inner.export(guarded)
        except Exception:
            self.counters.record_failure()
            return SpanExportResult.FAILURE
        if result is SpanExportResult.SUCCESS:
            self.counters.record_success()
        else:
            self.counters.record_failure()
        return result

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        try:
            return bool(self._inner.force_flush(timeout_millis))
        except Exception:
            return False

    def shutdown(self) -> None:
        try:
            self._inner.shutdown()
        except Exception:
            return None
