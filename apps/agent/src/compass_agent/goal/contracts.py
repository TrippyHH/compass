"""模型可提交的进展和委派，不接受调用方自行声明的来源权限。"""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, model_validator

from compass_agent.schemas import GoalProposal, RunContractModel, RunUUID

Key = Annotated[str, Field(pattern=r"^[a-z0-9_.:-]{1,80}$")]
Short = Annotated[str, Field(min_length=1, max_length=300)]


class Propose(GoalProposal):
    op: Literal["propose"]


class Finding(RunContractModel):
    evidence_ids: list[Short] = Field(default_factory=list, alias="evidenceIds", max_length=8)
    fact_key: Key | None = Field(default=None, alias="factKey")
    value: Annotated[Decimal, Field(strict=False, allow_inf_nan=False, max_digits=40)] | None = None
    unit: str | None = Field(default=None, max_length=20)


class LedgerItem(Finding):
    key: Key
    type: Literal["conclusion", "todo", "todo_done", "failure"]
    title: str = Field(min_length=1, max_length=200)
    text: str | None = Field(default=None, max_length=2000)
    required: bool = True
    acceptance_ids: list[Short] = Field(default_factory=list, alias="acceptanceIds", max_length=10)
    resolves: list[Short] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def check_evidence(self):
        if self.type == "conclusion" and not self.evidence_ids:
            raise ValueError("missing evidence")
        if self.type != "conclusion" and (self.acceptance_ids or self.resolves):
            raise ValueError("only conclusions can satisfy acceptance")
        return self


class Record(RunContractModel):
    op: Literal["record"]
    items: list[LedgerItem] = Field(min_length=1, max_length=10)


class Complete(RunContractModel):
    use_current: bool = Field(False, alias="useCurrent")
    op: Literal["complete"]
    expected_revision: int = Field(alias="expectedRevision", ge=1)


class Block(RunContractModel):
    op: Literal["block"]
    reason: str = Field(min_length=1, max_length=60)


GOAL_INPUT = TypeAdapter(Annotated[Propose | Record | Complete | Block, Field(discriminator="op")])


class InputRef(RunContractModel):
    kind: Literal["ledger", "evidence", "artifact"]
    id: str = Field(min_length=1, max_length=200)


class DelegationTask(RunContractModel):
    name: str = Field(min_length=1, max_length=40, pattern=r"\S")
    objective: str = Field(min_length=1, max_length=2000, pattern=r"\S")
    expectations: list[Short] = Field(default_factory=list, max_length=8)
    constraints: list[Short] = Field(default_factory=list, max_length=10)
    input_refs: list[Short] = Field(default_factory=list, alias="inputRefs", max_length=12)
    inputs: list[InputRef] = Field(default_factory=list, max_length=12)
    tools: list[Short] = Field(default_factory=list, max_length=8)
    connection_ids: list[RunUUID] = Field(default_factory=list, alias="connectionIds", max_length=4)
    max_steps: int = Field(default=3, alias="maxSteps", ge=3, le=8)


class ChildFinding(Finding):
    statement: str = Field(min_length=1, max_length=500)


class ChildReturn(RunContractModel):
    status: Literal["completed", "partial", "blocked"]
    summary: str = Field(min_length=1, max_length=1000)
    findings: list[ChildFinding] = Field(default_factory=list, max_length=20)
    artifact_refs: list[Short] = Field(default_factory=list, alias="artifactRefs", max_length=8)
    gaps: list[Short] = Field(default_factory=list, max_length=10)
    blockers: list[Short] = Field(default_factory=list, max_length=5)
    next_actions: list[Short] = Field(default_factory=list, alias="nextActions", max_length=5)


class Progress(RunContractModel):
    kind: Literal["progress"]
    summary: str = Field(min_length=1, max_length=120)


class Final(RunContractModel):
    kind: Literal["final"]
    result: ChildReturn


REPORT = TypeAdapter(Annotated[Progress | Final, Field(discriminator="kind")])
