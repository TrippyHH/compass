"""The allow-listed observation vocabulary shared by handles and the exporter.

Handles only ever write registered scalar fields. The exporter re-checks the same
registry so a future call site cannot smuggle an exception, a header or provider
payload through the SDK by accident.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Final

from opentelemetry.util.types import AttributeValue

OBSERVATION_SCOPE: Final = "compass.observability"
SPAN_REQUEST: Final = "compass.request"
SPAN_LOGICAL: Final = "compass.logical"
SPAN_ATTEMPT: Final = "compass.attempt"
SPAN_ROUTE: Final = "compass.route"
SPAN_WAIT: Final = "compass.wait"
SPAN_BACKOFF: Final = "compass.backoff"
SPAN_FINALIZE: Final = "compass.finalize"
SPAN_NAMES: Final = frozenset(
    {SPAN_REQUEST, SPAN_LOGICAL, SPAN_ATTEMPT, SPAN_ROUTE, SPAN_WAIT, SPAN_BACKOFF, SPAN_FINALIZE}
)

MAX_ATTRIBUTES: Final = 64
MAX_METADATA_CHARS: Final = 256
MAX_CONTENT_CHARS: Final = 16 * 1024
MAX_STRUCTURED_CHARS: Final = 8 * 1024
MAX_EVENTS: Final = 16

METADATA_PREFIX: Final = "langfuse.observation.metadata."
TRACE_METADATA_PREFIX: Final = "langfuse.trace.metadata."
TRACE_NAME_KEY: Final = "langfuse.trace.name"

# Business fields registered for span metadata. Everything else is dropped.
METADATA_FIELDS: Final = frozenset(
    {
        "actor_id",
        "attempt_count",
        "attempt_number",
        "binding_version",
        "call_id",
        "category_id",
        "cleanup_confirmed",
        "config_version",
        "cost_source",
        "cost_state",
        "delay_ms",
        "dictionary_version",
        "difficulty",
        "duration_ms",
        "environment",
        "error_code",
        "first_visible_ms",
        "instance_id",
        "known_estimated_usd",
        "known_input_tokens",
        "known_output_tokens",
        "known_reasoning_tokens",
        "model",
        "observation_mode",
        "parent_call_id",
        "provider_id",
        "purpose",
        "queue_capacity",
        "queue_wait_ms",
        "recorded",
        "requested_model",
        "response_model",
        "route_mode",
        "route_reason",
        "routing_version",
        "sampled",
        "scene_id",
        "sent",
        "simulation",
        "stage",
        "status",
        "streamed",
        "tenant_id",
        "unknown_cost_attempts",
        "unknown_outcome",
        "unknown_usage_attempts",
        "usage_complete",
        "workspace_id",
    }
)

# Trace-level metadata is intentionally smaller: Langfuse keeps it on the trace.
TRACE_METADATA_FIELDS: Final = frozenset(
    {"call_id", "environment", "instance_id", "purpose", "sampled", "simulation", "tenant_id"}
)

CONTENT_INPUT_KEY: Final = "langfuse.observation.input"
CONTENT_OUTPUT_KEY: Final = "langfuse.observation.output"
USAGE_DETAILS_KEY: Final = "langfuse.observation.usage_details"
COST_DETAILS_KEY: Final = "langfuse.observation.cost_details"
MODEL_KEY: Final = "langfuse.observation.model.name"
COMPLETION_START_KEY: Final = "langfuse.observation.completion_start_time"
OBSERVATION_TYPE_KEY: Final = "langfuse.observation.type"
OBSERVATION_LEVEL_KEY: Final = "langfuse.observation.level"

CONTENT_KEYS: Final = frozenset({CONTENT_INPUT_KEY, CONTENT_OUTPUT_KEY})
STRUCTURED_KEYS: Final = frozenset({USAGE_DETAILS_KEY, COST_DETAILS_KEY})
FIXED_KEYS: Final = frozenset(
    {
        OBSERVATION_TYPE_KEY,
        OBSERVATION_LEVEL_KEY,
        MODEL_KEY,
        COMPLETION_START_KEY,
    }
)
FIXED_TRACE_KEYS: Final = frozenset({TRACE_NAME_KEY})


def safe_value(value: object) -> str | bool | int | float | None:
    """Normalise one registered field; unsupported types are dropped, not stringified."""

    if isinstance(value, bool):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float):
        return value if value == value and value not in {float("inf"), float("-inf")} else None
    if isinstance(value, str):
        return value[:MAX_METADATA_CHARS]
    return None


def metadata_attributes(fields: Mapping[str, object]) -> dict[str, AttributeValue]:
    attributes: dict[str, AttributeValue] = {}
    for key, raw in fields.items():
        if key not in METADATA_FIELDS:
            continue
        value = safe_value(raw)
        if value is None:
            continue
        attributes[f"{METADATA_PREFIX}{key}"] = value
    return attributes


def trace_metadata_attributes(fields: Mapping[str, object]) -> dict[str, AttributeValue]:
    attributes: dict[str, AttributeValue] = {}
    for key, raw in fields.items():
        if key not in TRACE_METADATA_FIELDS:
            continue
        value = safe_value(raw)
        if value is None:
            continue
        attributes[f"{TRACE_METADATA_PREFIX}{key}"] = value
    return attributes


def scalar_attributes(fields: Mapping[str, object]) -> dict[str, AttributeValue]:
    """Safe non-metadata scalars such as model name and completion start time."""

    attributes: dict[str, AttributeValue] = {}
    model = safe_value(fields.get("model_name"))
    if isinstance(model, str) and model:
        attributes[MODEL_KEY] = model
    completion = safe_value(fields.get("completion_start"))
    if isinstance(completion, str) and completion:
        attributes[COMPLETION_START_KEY] = completion
    return attributes


def json_attribute(value: Mapping[str, object]) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return text[:MAX_STRUCTURED_CHARS]


def is_allowed_key(key: str) -> bool:
    if key in FIXED_KEYS or key in FIXED_TRACE_KEYS:
        return True
    if key in CONTENT_KEYS or key in STRUCTURED_KEYS:
        return True
    if key.startswith(METADATA_PREFIX):
        return key[len(METADATA_PREFIX) :] in METADATA_FIELDS
    if key.startswith(TRACE_METADATA_PREFIX):
        return key[len(TRACE_METADATA_PREFIX) :] in TRACE_METADATA_FIELDS
    return False


def sanitize_attributes(
    attributes: Mapping[str, object], *, capture_content: bool
) -> tuple[dict[str, AttributeValue], int]:
    """Return exporter-safe attributes and the number of dropped fields."""

    safe: dict[str, AttributeValue] = {}
    dropped = 0
    for key, raw in attributes.items():
        if not is_allowed_key(key):
            dropped += 1
            continue
        if key in CONTENT_KEYS:
            if not capture_content:
                dropped += 1
                continue
            if not isinstance(raw, str) or len(raw) > MAX_CONTENT_CHARS + 32:
                dropped += 1
                continue
            safe[key] = raw
            continue
        if key in STRUCTURED_KEYS:
            if not isinstance(raw, str) or len(raw) > MAX_STRUCTURED_CHARS + 32:
                dropped += 1
                continue
            try:
                parsed = json.loads(raw)
            except ValueError:
                dropped += 1
                continue
            if not isinstance(parsed, dict):
                dropped += 1
                continue
            safe[key] = raw
            continue
        value = safe_value(raw)
        if value is None:
            dropped += 1
            continue
        safe[key] = value
    return safe, dropped
