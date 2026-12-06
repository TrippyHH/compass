"""Fixed execution policies and output limits. Pure values only.

Two layers are kept deliberately separate:

- `LogicalPolicy` owns one logical model call and decides how many provider
  attempts it may use.
- `CallPolicy` describes exactly one attempt. It never authorises a retry, so the
  Runtime and adapters stay single-shot.
"""

import time
from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True, slots=True)
class OutputLimits:
    visible_input_bytes: int = 65_536
    schema_bytes: int = 16_384
    visible_output_bytes: int = 1_048_576
    private_reasoning_bytes: int = 1_048_576
    continuation_bytes: int = 1_048_576
    wire_response_bytes: int = 2_097_152
    messages: int = 64
    tools: int = 16


@dataclass(frozen=True, slots=True)
class LogicalPolicy:
    """Server-owned attempt budget for one logical call.

    The browser cannot raise these values: routing stages choose them from the
    server-side role. Classification, diagnostics and decisions use one attempt;
    main generation uses at most two.
    """

    max_attempts: Literal[1, 2] = 1
    attempt_timeout_s: float = 180.0

    def __post_init__(self) -> None:
        if self.max_attempts not in (1, 2):
            raise ValueError("logical policy allows one or two attempts")
        if not 0 < self.attempt_timeout_s <= 180:
            raise ValueError("attempt timeout must be within 180 seconds")


@dataclass(frozen=True, slots=True)
class CallPolicy:
    started_monotonic: float
    deadline_monotonic: float
    max_attempts: Literal[1] = 1
    allow_fallback: Literal[False] = False
    connect_timeout_s: float = 10.0
    cleanup_timeout_s: float = 2.0
    limits: OutputLimits = field(default_factory=OutputLimits)

    def __post_init__(self) -> None:
        if self.max_attempts != 1 or self.allow_fallback is not False:
            raise ValueError("one attempt is executed without fallback")
        budget = self.deadline_monotonic - self.started_monotonic
        # Monotonic addition is not exactly reversible; ignore a sub-microsecond
        # rounding overshoot while keeping the fixed 180-second ceiling.
        if not 0 < budget <= 180 + 1e-6:
            raise ValueError("call duration must be within 180 seconds")

    @property
    def remaining_seconds(self) -> float:
        return max(0.0, self.deadline_monotonic - time.monotonic())
