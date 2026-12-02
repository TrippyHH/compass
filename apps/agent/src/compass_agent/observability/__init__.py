"""Observation entry points for the Agent app.

The package is app-local on purpose: Web has its own BFF contract and no second
consumer exists yet. Public names stay small so call sites depend on handles, not on
the OpenTelemetry SDK.
"""

from __future__ import annotations

from .config import ObservabilityConfig, ObservabilityConfigError
from .handles import AttemptObservation, LogicalObservation, RequestObservation, SpanHandle
from .propagation import extract as extract_trace_context
from .propagation import inject as inject_trace_context
from .runtime import ObservabilityRuntime, config_from_settings

__all__ = [
    "AttemptObservation",
    "LogicalObservation",
    "ObservabilityConfig",
    "ObservabilityConfigError",
    "ObservabilityRuntime",
    "RequestObservation",
    "SpanHandle",
    "config_from_settings",
    "extract_trace_context",
    "inject_trace_context",
]
