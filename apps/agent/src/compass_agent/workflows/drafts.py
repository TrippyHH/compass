"""Short-lived, owner-scoped save offers for newly validated workflows."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import Lock
from uuid import UUID, uuid4

from compass_agent.schemas import TrustedContext, WorkflowDraftView

from .assets import WorkflowAssetError, scope_of

DRAFT_TTL_SECONDS = 1800
MAX_DRAFTS = 256


@dataclass(frozen=True, slots=True)
class DraftRecord:
    owner: tuple[UUID, UUID, UUID]
    expires_at: float
    value: WorkflowDraftView


class WorkflowDrafts:
    def __init__(self, *, ttl_seconds: int = DRAFT_TTL_SECONDS) -> None:
        self.ttl_seconds = ttl_seconds
        self._drafts: OrderedDict[UUID, DraftRecord] = OrderedDict()
        self._lock = Lock()

    def offer(
        self,
        context: TrustedContext,
        *,
        name: str,
        entry_contract: str,
        script_source: str,
        args: dict,
        summary: str = "",
    ) -> WorkflowDraftView:
        owner = scope_of(context)
        now = datetime.now(UTC)
        draft_id = uuid4()
        value = WorkflowDraftView(
            draft_id=draft_id,
            name=name,
            entry_contract=entry_contract,
            script_source=script_source,
            args=args,
            summary=summary,
            created_at=now,
            expires_at=now + timedelta(seconds=self.ttl_seconds),
        )
        deadline = now.timestamp() + self.ttl_seconds
        with self._lock:
            while self._drafts:
                first = next(iter(self._drafts.values()))
                if first.expires_at > now.timestamp() and len(self._drafts) < MAX_DRAFTS:
                    break
                self._drafts.popitem(last=False)
            self._drafts[draft_id] = DraftRecord(owner=owner, expires_at=deadline, value=value)
        return value

    def get(self, context: TrustedContext, draft_id: UUID) -> WorkflowDraftView:
        owner = scope_of(context)
        with self._lock:
            record = self._drafts.get(draft_id)
            if record is not None and record.expires_at <= datetime.now(UTC).timestamp():
                self._drafts.pop(draft_id, None)
                record = None
            if record is None or record.owner != owner:
                raise WorkflowAssetError("not_found", "保存邀请已失效，请重新运行分析。")
            return record.value


__all__ = ["DRAFT_TTL_SECONDS", "MAX_DRAFTS", "WorkflowDrafts"]
