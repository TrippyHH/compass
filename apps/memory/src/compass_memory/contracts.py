from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

MemoryType = Literal[
    "user_preference",
    "business_exception",
    "action_tracking",
    "decision_trace",
    "analytical_heuristic",
    "entity_alias",
]
Source = Literal["explicit", "manual_ui", "implicit_run", "implicit_goal"]
MID_TERM = {"business_exception", "action_tracking"}
Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Write(Contract):
    memory_type: MemoryType
    scope_level: Literal["user"] = "user"
    source_type: Source = "explicit"
    confidence: float = Field(1, ge=0, le=1, strict=True)
    evidence_snippet: str | None = Field(None, max_length=300)
    reference_time: AwareDatetime | None = None
    valid_to: AwareDatetime | None = None
    idempotency_key: str | None = Field(None, min_length=1, max_length=128)
    content: str = Field(min_length=1, max_length=500)
    entity_tags: list[Tag] = Field(default_factory=list, max_length=8)
    source_session_id: UUID | None = None
    source_run_id: str | None = Field(None, min_length=1, max_length=128)
    valid_days: int | None = Field(None, ge=0, le=3650, strict=True)

    @model_validator(mode="after")
    def validate_scope(self):
        if self.source_type.startswith("implicit") and not self.source_run_id:
            raise ValueError("自动提炼需要运行来源")
        if "\0" in self.content or any(
            "\0" in s
            for s in self.entity_tags
            + [self.source_run_id or "", self.idempotency_key or "", self.evidence_snippet or ""]
        ):
            raise ValueError("正文包含无效字符")
        return self


class Edit(Contract):
    content: str | None = Field(None, min_length=1, max_length=500, pattern=r"^[^\x00]+$")
    memory_type: MemoryType | None = None
    entity_tags: list[Tag] | None = Field(None, max_length=8)
    valid_to: AwareDatetime | None = None
    reactivate: bool = Field(False, strict=True)


class Preferences(Contract):
    auto_extract_enabled: bool = Field(strict=True)


class Filters(Contract):
    @model_validator(mode="after")
    def no_nul(self):
        if any("\x00" in v for v in (self.tag, self.q, self.source_run_id)):
            raise ValueError("非法筛选参数")
        return self

    status_group: Literal["active", "expired"] = "active"
    source_type: Source | Literal["", "implicit"] = ""
    memory_type: MemoryType | Literal[""] = ""
    source_run_id: str = Field("", max_length=128)
    q: str = Field("", max_length=500)
    tag: str = Field("", max_length=80)
    limit: int = Field(50, ge=1, le=100)


class Search(Contract):
    query: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00]+$")
    limit: int = Field(5, ge=1, le=10, strict=True)
    memory_type: MemoryType | Literal[""] = ""
    for_forget: bool = Field(False, strict=True)


class Item(Contract):
    id: UUID
    memory_type: MemoryType
    memory_tier: Literal["mid_term", "long_term"]
    scope_level: Literal["user", "workspace"]
    content: str
    entity_tags: list[str]
    source_session_id: UUID | None = None
    source_run_id: str | None
    status: Literal["active", "expired", "deleted", "superseded"]
    version: int
    source_type: Source
    confidence: float
    evidence_snippet: str | None
    updated_at: datetime
    valid_from: datetime
    valid_to: datetime | None


class Saved(Item):
    operation: Literal["ADD", "UPDATE", "NOOP", "SUPERSEDE"]
    superseded_id: UUID | None = None
    default_ttl_applied: bool
    rejected_reason: str | None = None


class Results(Contract):
    items: list[Item]


class Preload(Contract):
    user_preferences: list[Item]
    active_business_context: list[Item]
