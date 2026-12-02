"""Logical model call: bounded attempts, one deadline, one summary.

`ReliableExecutor` sits between ModelService and Runtime. It owns:

- the logical-call admission counter and the shared execution slot for each attempt;
- the serial attempt loop with an absolute deadline inherited from the caller;
- a short randomised backoff between a body-free transient rejection and the retry;
- cumulative queue wait, attempt metadata and per-field usage aggregation.

It never switches provider, model, capability or input snapshot, and it never
resumes a partial stream.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from time import monotonic
from typing import TYPE_CHECKING, Literal
from uuid import UUID, uuid4

from compass_agent.schemas import (
    AttemptSummary,
    ExecutionSummary,
    ModelUsage,
    OutputValidation,
)

from .admission import ExecutionGate, RuntimeOverloaded
from .contracts import (
    DeltaSink,
    ExecutionRequest,
    ModelOutput,
    RuntimeCancelled,
    RuntimeDelta,
    RuntimeResult,
    empty_output_for,
)
from .errors import RETRYABLE_CODES, RuntimeErrorInfo
from .policy import LogicalPolicy
from .runtime import Runtime

if TYPE_CHECKING:
    from compass_agent.observability.handles import AttemptObservation, LogicalObservation

type StopReason = Literal[
    "completed",
    "non_retryable",
    "attempts_exhausted",
    "deadline_exceeded",
    "canceled",
    "overloaded",
    "cleanup_unconfirmed",
]


def aggregate_usage(attempts: list[AttemptSummary], field: str) -> int | None:
    """Sum one usage field; any already-sent attempt without it keeps null."""

    if not attempts:
        return None
    values = [getattr(attempt.usage, field) for attempt in attempts]
    if any(value is None for value in values):
        return None
    return sum(value for value in values if value is not None)


def can_retry(result: RuntimeResult, content_exposed: bool) -> bool:
    return bool(
        result.status == "failed"
        and result.error is not None
        and result.error.code in RETRYABLE_CODES
        and result.error.recovery in {"not_sent_transient", "rejected_transient"}
        and not result.upstream_outcome_unknown
        and not content_exposed
        and result.cleanup_confirmed
    )


@dataclass(frozen=True, slots=True)
class ExecutionOutcome:
    result: RuntimeResult
    summary: ExecutionSummary


@dataclass(slots=True)
class LogicalRun:
    request: ExecutionRequest
    policy: LogicalPolicy
    started_monotonic: float
    queue_wait_ms: int = 0
    attempts: list[AttemptSummary] = field(default_factory=list)
    last: RuntimeResult | None = None

    def observe(
        self,
        attempt_id: UUID,
        number: int,
        result: RuntimeResult,
        started_at: datetime,
    ) -> None:
        self.last = result
        self.attempts.append(
            AttemptSummary(
                attempt_id=attempt_id,
                number=number,
                provider_id=result.provider_id,
                config_version=result.config_version,
                binding_version=result.binding_version,
                started_at=started_at,
                duration_ms=result.duration_ms,
                status=result.status,
                error_code=result.error.code if result.error else None,
                upstream_request_id=result.upstream_request_id,
                upstream_outcome_unknown=result.upstream_outcome_unknown,
                sent=result.upstream_sent,
                cleanup_confirmed=result.cleanup_confirmed,
                usage=result.usage if isinstance(result.usage, ModelUsage) else ModelUsage(),
            )
        )

    def finish(
        self,
        stop_reason: StopReason,
        *,
        error_code: str | None = None,
    ) -> ExecutionOutcome:
        last = self.last
        status: Literal["completed", "failed", "canceled", "incomplete"]
        if stop_reason == "completed":
            status = "completed"
        elif stop_reason == "canceled":
            status = "canceled"
        elif stop_reason in {"deadline_exceeded", "cleanup_unconfirmed"}:
            status = "incomplete" if last is not None and last.status == "incomplete" else "failed"
        elif last is not None:
            status = last.status
        else:
            status = "failed"

        error: RuntimeErrorInfo | None
        if stop_reason in {"completed", "canceled"}:
            error = None
        elif stop_reason == "deadline_exceeded":
            error = RuntimeErrorInfo("model_timeout")
        elif stop_reason == "overloaded":
            error = RuntimeErrorInfo("runtime_overloaded")
        elif stop_reason == "cleanup_unconfirmed":
            error = RuntimeErrorInfo("resource_cleanup_failed")
        else:
            error = last.error if last is not None else None
        if error_code is not None and error is None:
            error = RuntimeErrorInfo(error_code)  # type: ignore[arg-type]

        output: ModelOutput
        validation = OutputValidation()
        response_model = None
        upstream_request_id = None
        finish_reason = None
        upstream_sent = False
        outcome_unknown = False
        if last is not None:
            output = last.output
            validation = last.validation
            response_model = last.response_model
            upstream_request_id = last.upstream_request_id
            finish_reason = last.finish_reason
            upstream_sent = last.upstream_sent
            outcome_unknown = last.upstream_outcome_unknown
        else:
            output = empty_output_for(self.request.input)
        if status == "canceled" and any(attempt.sent for attempt in self.attempts):
            outcome_unknown = True

        spec = self.request.access.spec
        result = RuntimeResult(
            call_id=self.request.context.call_id,
            provider_id=spec.provider_id,
            config_version=spec.config_version,
            binding_version=spec.binding_version,
            requested_model=spec.api_model,
            status=status,
            duration_ms=max(0, int((monotonic() - self.started_monotonic) * 1000)),
            output=output,
            usage=ModelUsage(
                input_tokens=aggregate_usage(self.attempts, "input_tokens"),
                output_tokens=aggregate_usage(self.attempts, "output_tokens"),
                reasoning_tokens=aggregate_usage(self.attempts, "reasoning_tokens"),
            ),
            validation=validation.model_copy(deep=True),
            response_model=response_model,
            upstream_request_id=upstream_request_id,
            finish_reason=finish_reason,
            error=error,
            upstream_outcome_unknown=outcome_unknown,
            upstream_sent=upstream_sent,
            cleanup_confirmed=(
                last.cleanup_confirmed if last is not None else stop_reason != "cleanup_unconfirmed"
            ),
        )
        summary = ExecutionSummary(
            max_attempts=self.policy.max_attempts,
            queue_wait_ms=max(0, self.queue_wait_ms),
            stop_reason=stop_reason,
            attempts=list(self.attempts),
        )
        return ExecutionOutcome(result=result, summary=summary)


class ReliableExecutor:
    def __init__(
        self,
        runtime: Runtime,
        gate: ExecutionGate,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        jitter: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self.runtime = runtime
        self.gate = gate
        self._sleep = sleep
        self._jitter = jitter

    def jitter(self, low: float, high: float) -> float:
        return self._jitter(low, high)

    async def execute(
        self,
        request: ExecutionRequest,
        logical_policy: LogicalPolicy,
        emit: DeltaSink | None = None,
        observation: LogicalObservation | None = None,
    ) -> ExecutionOutcome:
        run = LogicalRun(
            request=request,
            policy=logical_policy,
            started_monotonic=monotonic(),
        )
        deadline = request.policy.deadline_monotonic
        loop = asyncio.get_running_loop()
        content_exposed = False
        streamed = bool(getattr(request.input, "stream", False))

        async def preview(event: RuntimeDelta) -> None:
            nonlocal content_exposed
            if event.type in {"text_delta", "tool_delta"}:
                # Record exposure before awaiting the public sink so a later attempt
                # can never replace an already visible answer.
                content_exposed = True
            if emit is not None:
                await emit(event)

        try:
            self.gate.enter()
        except RuntimeOverloaded:
            return run.finish("overloaded", error_code="runtime_overloaded")

        try:
            for number in range(1, logical_policy.max_attempts + 1):
                if loop.time() >= deadline:
                    return run.finish("deadline_exceeded", error_code="model_timeout")
                wait = observation.wait(attempt_number=number) if observation is not None else None
                queue_started = loop.time()
                queue_status = "completed"
                try:
                    async with asyncio.timeout_at(deadline):
                        await self.gate.acquire_slot()
                except asyncio.CancelledError:
                    queue_status = "canceled"
                    raise
                except TimeoutError:
                    queue_status = "failed"
                    raise
                finally:
                    waited_ms = max(0, int((loop.time() - queue_started) * 1000))
                    run.queue_wait_ms += waited_ms
                    if wait is not None:
                        wait.finish(
                            status=queue_status,
                            error_code="model_timeout" if queue_status == "failed" else None,
                            extra={"queue_wait_ms": waited_ms},
                        )
                # From here on this attempt owns the slot; waiters that timed out
                # or were cancelled never release it.
                cleanup_confirmed = True
                attempt_observation: AttemptObservation | None = None
                try:
                    attempt_started = loop.time()
                    if attempt_started >= deadline:
                        return run.finish("deadline_exceeded", error_code="model_timeout")
                    policy = replace(
                        request.policy,
                        started_monotonic=attempt_started,
                        deadline_monotonic=min(
                            deadline,
                            attempt_started + logical_policy.attempt_timeout_s,
                        ),
                    )
                    invocation = replace(request, policy=policy)
                    attempt_id = uuid4()
                    started_at = datetime.now(UTC)
                    if observation is not None:
                        attempt_observation = observation.attempt(
                            attempt_id=str(attempt_id),
                            number=number,
                            provider_id=str(request.access.spec.provider_id),
                            model=request.access.spec.api_model,
                            requested_model=request.access.spec.api_model,
                            config_version=request.access.spec.config_version,
                            binding_version=request.access.spec.binding_version,
                            streamed=streamed,
                        )
                        if attempt_observation is not None:
                            invocation = replace(invocation, observation=attempt_observation)
                    cleanup_confirmed = False
                    try:
                        result = await self.runtime.invoke(
                            invocation, preview if emit is not None else None
                        )
                    except RuntimeCancelled as exc:
                        cleanup_confirmed = exc.result.cleanup_confirmed
                        run.observe(attempt_id, number, exc.result, started_at)
                        _finish_attempt(observation, attempt_observation, request, exc.result)
                        raise
                    cleanup_confirmed = result.cleanup_confirmed
                    run.observe(attempt_id, number, result, started_at)
                    _finish_attempt(observation, attempt_observation, request, result)
                finally:
                    if attempt_observation is not None:
                        attempt_observation.abandon()
                    self.gate.finish_attempt(cleanup_confirmed=cleanup_confirmed)

                if not cleanup_confirmed:
                    return run.finish("cleanup_unconfirmed", error_code="resource_cleanup_failed")
                if result.status == "completed":
                    return run.finish("completed")
                if not can_retry(result, content_exposed):
                    return run.finish("non_retryable")
                if number == logical_policy.max_attempts:
                    return run.finish("attempts_exhausted")

                delay = self.jitter(0.1, 0.3)
                if loop.time() + delay + 0.010 >= deadline:
                    return run.finish("deadline_exceeded", error_code="model_timeout")
                backoff = (
                    observation.backoff(attempt_number=number) if observation is not None else None
                )
                backoff_status = "completed"
                try:
                    async with asyncio.timeout_at(deadline):
                        await self._sleep(delay)
                except asyncio.CancelledError:
                    backoff_status = "canceled"
                    raise
                except TimeoutError:
                    backoff_status = "failed"
                    raise
                finally:
                    if backoff is not None:
                        backoff.finish(
                            status=backoff_status,
                            error_code="model_timeout" if backoff_status == "failed" else None,
                            extra={"delay_ms": max(0, int(delay * 1000))},
                        )

            raise AssertionError("attempt policy must contain at least one attempt")
        except RuntimeCancelled:
            canceled = run.finish("canceled")
            raise RuntimeCancelled(canceled.result, canceled.summary) from None
        except asyncio.CancelledError:
            canceled = run.finish("canceled")
            raise RuntimeCancelled(canceled.result, canceled.summary) from None
        except TimeoutError:
            return run.finish("deadline_exceeded", error_code="model_timeout")
        finally:
            self.gate.leave()


def _finish_attempt(
    observation: LogicalObservation | None,
    attempt_observation: AttemptObservation | None,
    request: ExecutionRequest,
    result: RuntimeResult,
) -> None:
    """End one attempt span and feed its known/unknown cost into the logical call."""

    if observation is None or attempt_observation is None:
        return
    try:
        attempt_observation.finish(
            result,
            input_value=request.input,
            capture_content=observation.capture_content,
        )
        observation.record_attempt(attempt_observation)
    except Exception:
        return


__all__ = [
    "ExecutionOutcome",
    "LogicalRun",
    "ReliableExecutor",
    "StopReason",
    "aggregate_usage",
    "can_retry",
]
