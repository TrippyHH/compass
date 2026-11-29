"""Process-shared admission control for logical calls and execution slots.

One gate lives in the Agent lifespan. Every ModelService in the process shares it,
so logical-call admission (N) and provider execution capacity (K) are bounded for
the whole event loop rather than per service instance.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass


class RuntimeOverloaded(Exception):
    """Raised before any outbound request when a process limit is exhausted."""


@dataclass(frozen=True, slots=True)
class GateSnapshot:
    capacity: int
    max_inflight: int
    inflight: int
    active: int
    quarantined: int
    peak_active: int = 0
    peak_inflight: int = 0

    @property
    def available(self) -> int:
        return max(0, self.capacity - self.active)

    @property
    def overloaded(self) -> bool:
        return self.inflight >= self.max_inflight

    def as_dict(self) -> dict[str, int | bool]:
        return {
            "capacity": self.capacity,
            "max_inflight": self.max_inflight,
            "inflight": self.inflight,
            "active": self.active,
            "quarantined": self.quarantined,
            "available": self.available,
            "overloaded": self.overloaded,
            "peak_active": self.peak_active,
            "peak_inflight": self.peak_inflight,
        }


class ExecutionGate:
    """Logical-call slots plus provider execution slots.

    - `inflight` counts logical calls that entered the executor and have not
      finished (queued, backing off or executing).
    - `active` counts provider slots currently held, including quarantined ones.
    - `quarantined` counts slots whose resource cleanup could not be confirmed.

    Only the executor that acquired a slot may release or quarantine it, so a
    cancelled waiter never returns capacity it does not own.
    """

    def __init__(self, capacity: int = 8, max_inflight: int = 32) -> None:
        if not 1 <= capacity <= max_inflight <= 256 or capacity > 64:
            raise ValueError("invalid execution limits")
        self.capacity = capacity
        self.max_inflight = max_inflight
        self.inflight = 0
        self.active = 0
        self.quarantined = 0
        self.peak_active = 0
        self.peak_inflight = 0
        self.slots = asyncio.BoundedSemaphore(capacity)
        self.closing = False

    def enter(self) -> None:
        if self.closing:
            raise RuntimeOverloaded()
        if self.inflight >= self.max_inflight:
            raise RuntimeOverloaded()
        self.inflight += 1
        self.peak_inflight = max(self.peak_inflight, self.inflight)

    def leave(self) -> None:
        if self.inflight <= 0:
            raise RuntimeError("logical slot released twice")
        self.inflight -= 1

    async def acquire_slot(self) -> None:
        await self.slots.acquire()
        self.active += 1
        self.peak_active = max(self.peak_active, self.active)

    def finish_attempt(self, *, cleanup_confirmed: bool) -> None:
        if cleanup_confirmed:
            if self.active <= 0:
                raise RuntimeError("execution slot released twice")
            self.active -= 1
            self.slots.release()
        else:
            # Keep the slot occupied for the lifetime of this process.
            self.quarantined += 1

    def snapshot(self) -> GateSnapshot:
        return GateSnapshot(
            capacity=self.capacity,
            max_inflight=self.max_inflight,
            inflight=self.inflight,
            active=self.active,
            quarantined=self.quarantined,
            peak_active=self.peak_active,
            peak_inflight=self.peak_inflight,
        )

    def close(self) -> None:
        """Refuse new logical calls; already admitted calls keep their slots."""

        self.closing = True


__all__ = ["ExecutionGate", "GateSnapshot", "RuntimeOverloaded"]
