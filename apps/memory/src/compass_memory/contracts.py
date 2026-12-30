from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

MemoryType = Literal[
    "user_preference",
    "business_exception",
    "action_tracking",
    "decision_trace",
    "analytical_heuristic",
    "entity_alias",
]
MID_TERM = {"business_exception", "action_tracking"}
Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Write(Contract):
    memory_type: MemoryType
    scope_level: Literal["user", "workspace"] = "user"
    content: str = Field(min_length=1, max_length=500)
    entity_tags: list[Tag] = Field(default_factory=list, max_length=8)
    source_run_id: str | None = Field(None, min_length=1, max_length=128)
    valid_days: int | None = Field(None, ge=0, le=3650, strict=True)

    @model_validator(mode="after")
    def validate_scope(self):
        if self.memory_type == "user_preference" and self.scope_level != "user":
            raise ValueError("个人偏好仅能保存到个人范围")
        if "\0" in self.content or any(
            "\0" in s for s in self.entity_tags + [self.source_run_id or ""]
        ):
            raise ValueError("正文包含无效字符")
        return self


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
    source_run_id: str | None
    status: Literal["active", "expired", "deleted"]
    valid_from: datetime
    valid_to: datetime | None


class Saved(Item):
    default_ttl_applied: bool
    rejected_reason: str | None = None


class Results(Contract):
    items: list[Item]


class Preload(Contract):
    user_preferences: list[Item]
    active_business_context: list[Item]
