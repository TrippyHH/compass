"""Explicit W3C Trace Context propagation for trusted internal callers.

Browser headers never reach this module: the Web BFF drops them and only the
service-authenticated Agent entrypoint extracts a remote parent. Baggage is not
read or written, and malformed headers create a fresh local root instead of failing
the model task.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from opentelemetry.context import Context
from opentelemetry.trace import (
    NonRecordingSpan,
    Span,
    SpanContext,
    TraceFlags,
    TraceState,
    set_span_in_context,
)

TRACEPARENT_RE = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")
MAX_TRACESTATE_CHARS = 512

type Carrier = Mapping[str, str]


def _header(carrier: Carrier, name: str) -> str:
    for key, value in carrier.items():
        if key.lower() == name:
            return value.strip()
    return ""


def extract(carrier: Carrier | None) -> Context | None:
    """Return a parent context for a valid, authenticated traceparent."""

    if not carrier:
        return None
    raw = _header(carrier, "traceparent")
    if not raw or len(raw) != 55:
        return None
    match = TRACEPARENT_RE.match(raw)
    if match is None:
        return None
    trace_id = int(match.group(1), 16)
    span_id = int(match.group(2), 16)
    if trace_id == 0 or span_id == 0:
        return None
    flags = TraceFlags(int(match.group(3), 16))
    state = TraceState()
    raw_state = _header(carrier, "tracestate")
    if raw_state and len(raw_state) <= MAX_TRACESTATE_CHARS:
        try:
            state = TraceState.from_header([raw_state])
        except Exception:
            state = TraceState()
    context = SpanContext(
        trace_id=trace_id,
        span_id=span_id,
        is_remote=True,
        trace_flags=flags,
        trace_state=state,
    )
    return set_span_in_context(NonRecordingSpan(context), Context())


def inject(span: Span) -> dict[str, str]:
    """Return the W3C carrier for one local span; vendor tracestate is preserved."""

    context = span.get_span_context()
    flags = int(context.trace_flags) & 0xFF
    carrier = {
        "traceparent": f"00-{context.trace_id:032x}-{context.span_id:016x}-{flags:02x}",
    }
    state = context.trace_state.to_header() if context.trace_state else ""
    if state:
        carrier["tracestate"] = state[:MAX_TRACESTATE_CHARS]
    return carrier
