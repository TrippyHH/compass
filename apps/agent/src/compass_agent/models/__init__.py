"""Application-owned configuration snapshots; imports have no runtime side effects."""

from dataclasses import dataclass, field
from datetime import datetime

from compass_agent.llm.contracts import InvocationContext, ModelSpec
from compass_agent.llm.policy import CallPolicy


@dataclass(frozen=True, slots=True)
class PreparedCall:
    spec: ModelSpec
    context: InvocationContext
    policy: CallPolicy
    started_at: datetime
    deadline_at: datetime
    ciphertext: str = field(repr=False)
