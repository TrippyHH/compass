"""Explicit observation handles for one request, logical call and attempt.

Handles are created only by the process-wide :class:`ObservabilityRuntime` and are
passed explicitly through the call chain. They never rely on a ContextVar, so a
cancelled or background task cannot report into another request's trace. Every
public method is failure-isolated: observation errors must not change the model
result, retry budget or cancellation semantics.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from opentelemetry.trace import Span, SpanKind, Status, StatusCode, Tracer, set_span_in_context

from compass_agent.llm.contracts import ModelInput, RuntimeResult
from compass_agent.schemas import ExecutionSummary, ModelUsage

from . import content as content_capture
from . import fields as registry
from . import propagation

type JsonScalar = str | bool | int | float


class ObservationHook(Protocol):
    """The narrow surface the Runtime and adapters may use for one attempt."""

    def mark_first_visible(self) -> None: ...


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _trace_id(span: Span) -> str:
    return format(span.get_span_context().trace_id, "032x")


def _sampled(span: Span) -> bool:
    return bool(span.get_span_context().trace_flags.sampled)


def _otel_status(status: str) -> Status:
    if status in {"failed", "incomplete"}:
        return Status(StatusCode.ERROR)
    return Status(StatusCode.UNSET)


@dataclass(slots=True)
class _SpanCore:
    tracer: Tracer = field(repr=False)
    span: Span = field(repr=False)
    name: str = ""
    started: float = field(default_factory=time.monotonic)
    fields: dict[str, JsonScalar] = field(default_factory=dict)
    ended: bool = False
    trace: bool = False
    environment: str = "local"
    instance_id: str = ""
    mode: str = "metadata"
    capture_content: bool = False

    def set(self, **values: object) -> None:
        for key, value in values.items():
            normalised = registry.safe_value(value)
            if normalised is not None:
                self.fields[key] = normalised

    def child(self, name: str) -> Span:
        return self.tracer.start_span(
            name,
            context=set_span_in_context(self.span),
            kind=SpanKind.INTERNAL,
        )

    def finish(
        self,
        *,
        status: str | None = None,
        error_code: str | None = None,
        extra: dict[str, JsonScalar] | None = None,
        level: str | None = None,
        duration_ms: float | None = None,
    ) -> None:
        if self.ended:
            return
        self.ended = True
        try:
            self.set(**(extra or {}))
            if status is not None:
                self.fields["status"] = status
            if error_code:
                self.fields["error_code"] = error_code
            self.fields.setdefault("environment", self.environment)
            self.fields.setdefault("instance_id", self.instance_id)
            self.fields.setdefault("observation_mode", self.mode)
            if duration_ms is None:
                duration_ms = max(0.0, (time.monotonic() - self.started) * 1000.0)
            self.fields.setdefault("duration_ms", round(duration_ms, 3))
            attributes: dict[str, Any] = registry.metadata_attributes(self.fields)
            if self.trace:
                attributes.update(registry.trace_metadata_attributes(self.fields))
                attributes[registry.TRACE_NAME_KEY] = registry.SPAN_REQUEST
            if level is not None:
                attributes[registry.OBSERVATION_LEVEL_KEY] = level
            for key, value in attributes.items():
                self.span.set_attribute(key, value)
            self.span.set_status(_otel_status(status or "completed"))
        except Exception:
            return
        finally:
            try:
                self.span.end()
            except Exception:
                pass


class SpanHandle:
    """One named child span such as route, wait, backoff or finalize."""

    def __init__(self, core: _SpanCore) -> None:
        self._core = core

    @property
    def active(self) -> bool:
        return not self._core.ended

    def set(self, **values: object) -> None:
        try:
            self._core.set(**values)
        except Exception:
            return

    def finish(
        self,
        *,
        status: str = "completed",
        error_code: str | None = None,
        extra: dict[str, JsonScalar] | None = None,
        duration_ms: float | None = None,
    ) -> None:
        self._core.finish(
            status=status, error_code=error_code, extra=extra, duration_ms=duration_ms
        )


class RequestObservation:
    """The root of one accepted Agent request."""

    def __init__(self, core: _SpanCore, *, call_id: str) -> None:
        self._core = core
        self.call_id = call_id
        self.trace_id = _trace_id(core.span)
        self.sampled = _sampled(core.span)
        self._first_visible_ms: float | None = None
        self._ended = False
        self._inputs: list[int | None] = []
        self._outputs: list[int | None] = []
        self._reasoning: list[int | None] = []
        self._costs: list[float | None] = []

    # -- identity ---------------------------------------------------------

    def headers(self) -> dict[str, str]:
        return {
            "X-Compass-Trace-Id": self.trace_id,
            "X-Compass-Trace-Sampled": "1" if self.sampled else "0",
        }

    def carrier(self) -> dict[str, str]:
        try:
            return propagation.inject(self._core.span)
        except Exception:
            return {}

    def child(self, name: str, **values: object) -> SpanHandle | None:
        try:
            core = _SpanCore(
                tracer=self._core.tracer,
                span=self._core.child(name),
                name=name,
                environment=self._core.environment,
                instance_id=self._core.instance_id,
                mode=self._core.mode,
                capture_content=self._core.capture_content,
            )
            core.set(sampled=self.sampled, **values)
            return SpanHandle(core)
        except Exception:
            return None

    def route(self) -> SpanHandle | None:
        return self.child(registry.SPAN_ROUTE, stage="route", call_id=self.call_id)

    def set(self, **values: object) -> None:
        try:
            self._core.set(**values)
        except Exception:
            return

    def mark_first_visible(self) -> None:
        if self._first_visible_ms is not None:
            return
        self._first_visible_ms = max(0.0, (time.monotonic() - self._core.started) * 1000.0)
        self.set(first_visible_ms=round(self._first_visible_ms, 3))

    def accumulate(self, summary: ExecutionSummary | None, costs: list[float | None]) -> None:
        """Add one logical call's attempts so the root reports known/unknown totals."""

        try:
            attempts = list(summary.attempts) if summary is not None else []
            for attempt in attempts:
                usage = attempt.usage
                self._inputs.append(usage.input_tokens)
                self._outputs.append(usage.output_tokens)
                self._reasoning.append(usage.reasoning_tokens)
            self._costs.extend(costs)
            self.set(
                attempt_count=len(self._inputs),
                known_input_tokens=_aggregate(self._inputs),
                known_output_tokens=_aggregate(self._outputs),
                known_reasoning_tokens=_aggregate(self._reasoning),
                unknown_usage_attempts=sum(
                    1
                    for input_tokens, output_tokens in zip(
                        self._inputs, self._outputs, strict=False
                    )
                    if input_tokens is None or output_tokens is None
                ),
                usage_complete=bool(self._inputs)
                and all(
                    input_tokens is not None and output_tokens is not None
                    for input_tokens, output_tokens in zip(
                        self._inputs, self._outputs, strict=False
                    )
                ),
                known_estimated_usd=(
                    round(sum(cost for cost in self._costs if cost is not None), 6)
                    if any(cost is not None for cost in self._costs)
                    else None
                ),
                unknown_cost_attempts=sum(1 for cost in self._costs if cost is None),
            )
        except Exception:
            return

    # -- children ---------------------------------------------------------

    def logical(
        self,
        *,
        stage: str,
        call_id: str,
        provider_id: str | None = None,
        purpose: str = "chat",
    ) -> LogicalObservation | None:
        try:
            core = _SpanCore(
                tracer=self._core.tracer,
                span=self._core.child(registry.SPAN_LOGICAL),
                name=registry.SPAN_LOGICAL,
                environment=self._core.environment,
                instance_id=self._core.instance_id,
                mode=self._core.mode,
                capture_content=self._core.capture_content,
            )
            core.set(
                call_id=call_id,
                parent_call_id=self.call_id,
                stage=stage,
                purpose=purpose,
                sampled=self.sampled,
                streamed=False,
            )
            if provider_id:
                core.set(provider_id=provider_id)
            return LogicalObservation(core, request=self)
        except Exception:
            return None

    def finish(
        self,
        *,
        status: str,
        error_code: str | None = None,
        usage: ModelUsage | None = None,
        attempts: list[Any] | None = None,
        known_usd: float | None = None,
        unknown_cost_attempts: int | None = None,
    ) -> None:
        if self._ended:
            return
        self._ended = True
        try:
            if usage is not None:
                self._core.set(
                    known_input_tokens=usage.input_tokens,
                    known_output_tokens=usage.output_tokens,
                    known_reasoning_tokens=usage.reasoning_tokens,
                )
            if attempts is not None:
                self._core.set(unknown_usage_attempts=_unknown_usage(attempts))
            if known_usd is not None:
                self._core.set(known_estimated_usd=round(known_usd, 6))
            if unknown_cost_attempts is not None:
                self._core.set(unknown_cost_attempts=unknown_cost_attempts)
            level = "WARNING" if status == "canceled" else None
            self._core.finish(status=status, error_code=error_code, level=level)
        except Exception:
            return


def _unknown_usage(attempts: list[Any]) -> int:
    unknown = 0
    for attempt in attempts:
        usage = getattr(attempt, "usage", None)
        if usage is None or usage.input_tokens is None or usage.output_tokens is None:
            unknown += 1
    return unknown


class LogicalObservation:
    """One classification or inference logical call."""

    def __init__(self, core: _SpanCore, *, request: RequestObservation) -> None:
        self._core = core
        self.request = request
        self._attempt_costs: list[float | None] = []
        self._ended = False

    @property
    def active(self) -> bool:
        return not self._ended

    @property
    def purpose(self) -> str:
        value = self._core.fields.get("purpose")
        return value if isinstance(value, str) and value else "chat"

    @property
    def capture_content(self) -> bool:
        return self._core.capture_content

    def bind_model(
        self,
        *,
        model: str,
        config_version: int,
        binding_version: int,
        streamed: bool,
    ) -> None:
        self._core.set(
            model=model,
            config_version=config_version,
            binding_version=binding_version,
            streamed=streamed,
        )

    def set(self, **values: object) -> None:
        self._core.set(**values)

    def wait(self, *, attempt_number: int) -> SpanHandle | None:
        return self._child(registry.SPAN_WAIT, attempt_number=attempt_number)

    def backoff(self, *, attempt_number: int) -> SpanHandle | None:
        return self._child(registry.SPAN_BACKOFF, attempt_number=attempt_number)

    def finalize(self) -> SpanHandle | None:
        return self._child(registry.SPAN_FINALIZE)

    def attempt(
        self,
        *,
        attempt_id: str,
        number: int,
        provider_id: str,
        model: str,
        requested_model: str,
        config_version: int,
        binding_version: int,
        streamed: bool,
    ) -> AttemptObservation | None:
        try:
            core = _SpanCore(
                tracer=self._core.tracer,
                span=self._core.child(registry.SPAN_ATTEMPT),
                name=registry.SPAN_ATTEMPT,
                environment=self._core.environment,
                instance_id=self._core.instance_id,
                mode=self._core.mode,
                capture_content=self._core.capture_content,
            )
            core.set(
                call_id=self._core.fields.get("call_id"),
                parent_call_id=self.request.call_id,
                attempt_id=attempt_id,
                attempt_number=number,
                stage=self._core.fields.get("stage"),
                purpose=self.purpose,
                sampled=self.request.sampled,
                provider_id=provider_id,
                model=model,
                requested_model=requested_model,
                config_version=config_version,
                binding_version=binding_version,
                streamed=streamed,
            )
            return AttemptObservation(core)
        except Exception:
            return None

    def record_attempt(self, attempt: AttemptObservation) -> None:
        try:
            self._attempt_costs.append(attempt.estimated_usd)
            self._core.set(
                attempt_count=len(self._attempt_costs),
                unknown_cost_attempts=sum(1 for cost in self._attempt_costs if cost is None),
                known_estimated_usd=round(
                    sum(cost for cost in self._attempt_costs if cost is not None), 6
                )
                if any(cost is not None for cost in self._attempt_costs)
                else None,
            )
        except Exception:
            return

    def finish(
        self,
        *,
        status: str,
        error_code: str | None = None,
        summary: ExecutionSummary | None = None,
        recorded: bool | None = None,
    ) -> None:
        if self._ended:
            return
        self._ended = True
        try:
            if recorded is False:
                status = "failed"
                error_code = "record_write_failed"
            attempts = list(summary.attempts) if summary is not None else []
            if summary is not None:
                self._core.set(
                    queue_wait_ms=summary.queue_wait_ms,
                    attempt_count=len(attempts),
                    usage_complete=_usage_complete(attempts),
                    unknown_usage_attempts=_unknown_usage(attempts),
                    known_input_tokens=_sum(attempts, "input_tokens"),
                    known_output_tokens=_sum(attempts, "output_tokens"),
                    known_reasoning_tokens=_sum(attempts, "reasoning_tokens"),
                )
            if recorded is not None:
                self._core.set(recorded=recorded)
            self.request.accumulate(summary, self._attempt_costs)
            level = "WARNING" if status == "canceled" else None
            self._core.finish(status=status, error_code=error_code, level=level)
        except Exception:
            return

    def _child(self, name: str, **values: object) -> SpanHandle | None:
        try:
            core = _SpanCore(
                tracer=self._core.tracer,
                span=self._core.child(name),
                name=name,
                environment=self._core.environment,
                instance_id=self._core.instance_id,
                mode=self._core.mode,
                capture_content=self._core.capture_content,
            )
            core.set(
                call_id=self._core.fields.get("call_id"),
                stage=self._core.fields.get("stage"),
                sampled=self.request.sampled,
                **values,
            )
            return SpanHandle(core)
        except Exception:
            return None


def _aggregate(values: list[int | None]) -> int | None:
    known = [value for value in values if value is not None]
    return int(sum(known)) if known else None


def _sum(attempts: list[Any], field_name: str) -> int | None:
    values = [getattr(attempt.usage, field_name) for attempt in attempts]
    known = [value for value in values if value is not None]
    return int(sum(known)) if known else None


def _usage_complete(attempts: list[Any]) -> bool:
    return bool(attempts) and all(
        attempt.usage.input_tokens is not None and attempt.usage.output_tokens is not None
        for attempt in attempts
    )


_COST_SOURCE_RANK = {"": 0, "sdk_local": 1, "sdk_callback": 2}


@dataclass(slots=True)
class _CostReceipt:
    value: float | None = None
    source: str = ""
    closed: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def record(self, value: object, *, source: str = "sdk_callback") -> None:
        if isinstance(value, bool):
            return
        if not isinstance(value, (int, float)):
            return
        number = float(value)
        if not math.isfinite(number) or number < 0:
            return
        with self._lock:
            if self.closed:
                return
            # A callback amount outranks the local SDK estimate; equal sources keep the
            # first finite value so late duplicates never double-log.
            if self.value is None or _COST_SOURCE_RANK.get(source, 0) > _COST_SOURCE_RANK.get(
                self.source, 0
            ):
                self.value = round(number, 6)
                self.source = source

    def close(self) -> None:
        with self._lock:
            self.closed = True

    @property
    def known(self) -> float | None:
        with self._lock:
            return self.value


class AttemptObservation:
    """One actual Runtime attempt, mapped to a Langfuse generation."""

    def __init__(self, core: _SpanCore) -> None:
        self._core = core
        self.receipt = _CostReceipt()
        self._first_visible_ms: float | None = None
        self._completion_start: str | None = None
        self._ended = False
        self.estimated_usd: float | None = None
        self.usage_complete = False
        self._cost_source = ""

    def set(self, **values: object) -> None:
        self._core.set(**values)

    def mark_first_visible(self) -> None:
        if self._first_visible_ms is not None:
            return
        self._first_visible_ms = max(0.0, (time.monotonic() - self._core.started) * 1000.0)
        self._completion_start = _now_iso()
        self._core.set(first_visible_ms=round(self._first_visible_ms, 3))

    def record_cost(self, value: object, *, source: str) -> None:
        """Accept a finite SDK amount without changing execution or retry decisions."""

        if not source or not _sampled(self._core.span):
            return
        self.receipt.record(value, source=source)
        if self.receipt.known is not None and self.receipt.source == source:
            self._cost_source = source

    # -- LiteLLM dynamic callbacks ---------------------------------------

    async def success_callback(
        self,
        kwargs: dict | None = None,
        response_obj: object = None,
        start_time: object = None,
        end_time: object = None,
        *args: object,
    ) -> None:
        try:
            details = kwargs if isinstance(kwargs, dict) else {}
            self.receipt.record(details.get("response_cost"), source="sdk_callback")
            if self.receipt.known is not None and self.receipt.source == "sdk_callback":
                self._cost_source = "sdk_callback"
        except Exception:
            return

    async def failure_callback(
        self,
        kwargs: dict | None = None,
        response_obj: object = None,
        start_time: object = None,
        end_time: object = None,
        *args: object,
    ) -> None:
        return None

    def callbacks(self) -> tuple[list[Any], list[Any]]:
        if not _sampled(self._core.span):
            return [], []
        return [self.success_callback], [self.failure_callback]

    # -- completion -------------------------------------------------------

    def finish(
        self,
        result: RuntimeResult,
        *,
        input_value: ModelInput | None = None,
        capture_content: bool = False,
    ) -> None:
        if self._ended:
            return
        self._ended = True
        try:
            usage = result.usage if isinstance(result.usage, ModelUsage) else ModelUsage()
            complete = usage.input_tokens is not None and usage.output_tokens is not None
            self.usage_complete = complete
            usage_details: dict[str, int] = {}
            if usage.input_tokens is not None:
                usage_details["input"] = int(usage.input_tokens)
            if usage.output_tokens is not None:
                usage_details["output"] = int(usage.output_tokens)
            cost = self.receipt.known
            estimated = (
                cost if complete and cost is not None and result.status == "completed" else None
            )
            self.estimated_usd = estimated
            self._core.set(
                status=result.status,
                error_code=result.error.code if result.error is not None else None,
                sent=result.upstream_sent,
                unknown_outcome=result.upstream_outcome_unknown,
                cleanup_confirmed=result.cleanup_confirmed,
                usage_complete=complete,
                known_input_tokens=usage.input_tokens,
                known_output_tokens=usage.output_tokens,
                known_reasoning_tokens=usage.reasoning_tokens,
                response_model=result.response_model,
                requested_model=result.requested_model,
                model=result.response_model or result.requested_model,
                cost_state="complete_estimate" if estimated is not None else "unknown",
                known_estimated_usd=estimated,
                cost_source=self._cost_source or None,
                duration_ms=result.duration_ms,
            )
            # Attempts add native usage/cost fields manually, so fill the same
            # cross-span defaults that _SpanCore.finish would otherwise add.
            self._core.fields.setdefault("environment", self._core.environment)
            self._core.fields.setdefault("instance_id", self._core.instance_id)
            self._core.fields.setdefault("observation_mode", self._core.mode)
            extra: dict[str, Any] = {}
            if usage_details:
                extra[registry.USAGE_DETAILS_KEY] = registry.json_attribute(usage_details)
            if estimated is not None:
                extra[registry.COST_DETAILS_KEY] = registry.json_attribute({"total": estimated})
                extra[registry.MODEL_KEY] = result.response_model or result.requested_model
            if self._completion_start is not None and _streamed(self._core.fields):
                extra[registry.COMPLETION_START_KEY] = self._completion_start
            attributes: dict[str, Any] = registry.metadata_attributes(self._core.fields)
            attributes.update(extra)
            attributes[registry.OBSERVATION_TYPE_KEY] = "generation"
            if capture_content:
                input_preview = (
                    content_capture.capture_input(input_value) if input_value is not None else None
                )
                if input_preview:
                    attributes[registry.CONTENT_INPUT_KEY] = input_preview
                output_preview = content_capture.capture_output(result.output)
                if output_preview:
                    attributes[registry.CONTENT_OUTPUT_KEY] = output_preview
            for key, value in attributes.items():
                self._core.span.set_attribute(key, value)
            self._core.span.set_status(_otel_status(result.status))
            if result.status == "canceled":
                self._core.span.set_attribute(registry.OBSERVATION_LEVEL_KEY, "WARNING")
        except Exception:
            return
        finally:
            self.receipt.close()
            try:
                self._core.span.end()
            except Exception:
                pass

    def abandon(self) -> None:
        """End an attempt observation that never reached a RuntimeResult."""

        if self._ended:
            return
        self._ended = True
        self.receipt.close()
        self._core.finish(status="failed", error_code="internal_error")


def _streamed(fields: dict[str, JsonScalar]) -> bool:
    return bool(fields.get("streamed"))


__all__ = [
    "AttemptObservation",
    "LogicalObservation",
    "ObservationHook",
    "RequestObservation",
    "SpanHandle",
]
