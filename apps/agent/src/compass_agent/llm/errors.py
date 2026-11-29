"""Execution error vocabulary. No HTTP status or provider text belongs here."""

from typing import Literal

type RuntimeErrorCode = Literal[
    "validation_failed",
    "capability_not_supported",
    "model_authentication_failed",
    "model_rate_limited",
    "model_timeout",
    "model_unavailable_upstream",
    "model_request_rejected",
    "provider_protocol_error",
    "stream_interrupted",
    "output_truncated",
    "model_refused",
    "empty_output",
    "invalid_json",
    "schema_validation_failed",
    "invalid_tool_arguments",
    "continuation_invalid",
    "continuation_too_large",
    "response_too_large",
    "runtime_overloaded",
    "resource_cleanup_failed",
    "internal_error",
]

type Recovery = Literal["not_sent_transient", "rejected_transient", "never"]

RETRYABLE_CODES: frozenset[str] = frozenset({"model_rate_limited", "model_unavailable_upstream"})


def classify_recovery(
    *,
    code: RuntimeErrorCode,
    status_code: int | None,
    sent: bool,
    outcome_unknown: bool,
    has_partial: bool,
) -> Recovery:
    """Decide whether the current attempt is safe to repeat.

    Only confirmed-unsent transient connection failures and body-free 429/5xx
    rejections may recover. A sent request with an unknown result, any exposed
    fragment, or a non-retryable error is never repeated.
    """

    if outcome_unknown or has_partial:
        return "never"
    if code not in RETRYABLE_CODES:
        return "never"
    if status_code == 429 or (isinstance(status_code, int) and 500 <= status_code <= 599):
        return "rejected_transient"
    if sent is False and code == "model_unavailable_upstream":
        return "not_sent_transient"
    return "never"


class RuntimeErrorInfo:
    """Safe, serialisable execution error information."""

    __slots__ = ("code", "recovery")
    code: RuntimeErrorCode
    recovery: Recovery

    def __init__(self, code: RuntimeErrorCode, recovery: Recovery = "never") -> None:
        self.code = code
        self.recovery = recovery

    def __repr__(self) -> str:
        return f"RuntimeErrorInfo(code={self.code!r}, recovery={self.recovery!r})"

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, RuntimeErrorInfo)
            and other.code == self.code
            and other.recovery == self.recovery
        )

    def __hash__(self) -> int:
        return hash((self.code, self.recovery))


class RuntimeFailure(Exception):
    """Raised by capability checks, adapters and transports with a safe code."""

    def __init__(self, code: RuntimeErrorCode) -> None:
        self.error = RuntimeErrorInfo(code)
        super().__init__(code)
