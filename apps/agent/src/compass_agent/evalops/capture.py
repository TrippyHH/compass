"""Bounded observations. No I/O, tool arguments, connection secrets or model content."""

import base64
import hashlib
import json
import re
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

# Original format of client/analysis-goal-mode.ts. Legacy Goal tasks lack a trusted original.
GOAL_PREFIX = "请以长任务目标模式持续推进以下目标，先拟定目标和验收条件供我确认：\n\n"
Label = Annotated[
    str, StringConstraints(min_length=1, max_length=256, pattern=r"^[^\x00]*[^\s\x00][^\x00]*$")
]


class _Department(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: Label
    name: Label


class _Submission(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    input_mode: Literal["manual_goal", "chat", "other"]
    goal_prefix: str | None = None
    entry: Literal["new_chat", "session", "boards", "prompt", "other"]
    device_type: Literal["desktop", "phone", "tablet", "other"]
    tenant_name: Label | None = None
    workspace_name: Label | None = None
    departments: list[_Department] | None = None
    prefill_ids: list[Label] = Field(max_length=32)
    skill_sources_known: bool


def submission(header: str | None) -> dict | None:
    """Discard malformed optional metadata before it reaches the admission transaction."""
    if not header or len(header) > 4096 or not re.fullmatch(r"[\w-]+", header, flags=re.ASCII):
        return None
    try:
        fields = _Submission.model_validate_json(
            base64.urlsafe_b64decode(header + "=" * (-len(header) % 4))
        )
        if fields.goal_prefix not in (None, GOAL_PREFIX):
            return None
        if fields.input_mode == "manual_goal" and fields.goal_prefix is None:
            return None
        return fields.model_dump(mode="json", exclude_none=True)
    except ValueError:
        return None


# Context is local to one physical tool attempt. asyncio.to_thread copies that context
# into the existing acceptance transaction. Nested attempts get their own buffer.
query_facts: ContextVar[tuple[UUID, list[dict]] | None] = ContextVar("query_facts", default=None)


def note_query(
    kind: Literal["metric", "sql"], authorization: Literal["denied", "allowed"], *, window=None
):
    """At the final authorization gate or just before business SQL. Never record probes."""
    state = query_facts.get()
    if not state or len(state[1]) >= 8:
        return
    record = {"kind": kind, "authorization": authorization, "at": datetime.now(UTC).isoformat()}
    if isinstance(window, dict):
        for key in ("start", "end"):
            value = window.get(key)
            if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                record[key] = value
    state[1].append(record)


def attach_queries(attempt):
    state = query_facts.get()
    if state and state[0] == attempt.id and state[1]:
        attempt.receipt = {**attempt.receipt, "businessQueries": list(state[1])}


def remember_targets(frame, registry, question):
    """Keep a bounded lookup record outside the model input, receipt and replay digest."""
    try:
        targets = registry.get("metric_targets")
        if (
            not isinstance(targets, list)
            or len(targets) > 8
            or (registry.get("capabilities") or {}).get("read") is not True
            or not question
            or len(question) >= 2400
        ):
            return
        if len(json.dumps(targets, ensure_ascii=False).encode()) > 4096:
            return
        for item in targets:
            ids, term = item["ids"], item["term"]
            if (
                not isinstance(term, str)
                or not term.strip()
                or not isinstance(ids, list)
                or len(ids) > 8
                or not all(isinstance(key, str) and key for key in ids)
            ):
                return
        frame["metricLookup"] = {
            "question": hashlib.sha256(question.encode()).hexdigest(),
            "targets": targets,
        }
    except (AttributeError, TypeError, KeyError, ValueError, RecursionError):
        return


def metric_ref(raw):
    if not isinstance(raw, dict):
        return None
    identifier = raw.get("asset_id") or raw.get("id")
    version = raw.get("version") or raw.get("version_id") or raw.get("versionId")
    name = raw.get("name")
    if identifier and version and isinstance(name, str) and name.strip():
        return {"id": str(identifier), "version": str(version), "name": name}
    return None


def remember_resolution(journal, execution, mention, result, previous):
    """Keep the candidate set as it existed before the user chose a meaning."""
    try:
        options = result.get("options") or ([result["metric"]] if result.get("metric") else [])
        if not options:
            return
        summaries = [ref for opt in options if (ref := metric_ref(opt))]
        prior = next(
            (
                metric_ref(opt)
                for opt in options
                if previous
                and (opt.get("asset_id"), opt.get("version_id"))
                == (previous.get("asset_id"), previous.get("version_id"))
            ),
            None,
        )
        store = journal.__dict__.setdefault("semantic_facts", {})
        store[(str(execution.step_id), execution.call_id)] = {
            "kind": "resolve",
            "at": datetime.now(UTC).isoformat(),
            "subject": mention,
            "metrics": summaries[:16] if len(summaries) <= 16 else None,
            "prior": prior,
            "defined": True if any(v.get("formula") or v.get("summary") for v in options) else None,
            "executable": True
            if any(v.get("executable") is True for v in options)
            else False
            if all(v.get("executable") is False for v in options)
            else None,
        }
    except (AttributeError, TypeError, ValueError, KeyError):
        return


def remember_metric(journal, execution, records, started_at):
    # A plain in-process query has no physical AgentAttempt. Its authorization and
    # dispatch belong to the private batch receipt, never to the model observation.
    try:
        store = journal.__dict__.setdefault("semantic_facts", {})
        store[(str(execution.step_id), execution.call_id)] = {
            "kind": "metric",
            "at": started_at,
            "dispatches": records,
        }
    except (AttributeError, TypeError):
        return


def batch_receipt(journal, step, results):
    # Optional metadata must never break the existing encrypted checkpoint write.
    try:
        receipt = _collect(journal, step, results)
        if (
            receipt
            and len(json.dumps(receipt, ensure_ascii=False, allow_nan=False).encode()) <= 16384
        ):
            return receipt
    except (AttributeError, TypeError, KeyError, ValueError, RecursionError):
        pass
    return {}


def _collect(journal, step, results):
    facts = getattr(journal, "semantic_facts", {})
    if not facts:
        return {}
    records = []
    for call, result in zip(step.tool_calls, results, strict=False):
        entry = facts.pop((str(step.id), call.id), None)
        if not entry:
            continue
        if entry["kind"] == "metric":
            payload = result.payload if isinstance(result.payload, dict) else {}
            if result.reason_code in {
                "forbidden",
                "source_access_denied",
                "delegation_out_of_scope",
            }:
                entry["denied"] = True
            entry["metric"] = metric_ref(payload.get("metric"))
            entry["receipt"] = payload.get("resultId")
            entry["timezone"] = (payload.get("metric") or {}).get("timezone")
            scope = payload.get("data_scope")
            if isinstance(scope, dict) and isinstance(scope.get("all_regions"), bool):
                entry["scope"] = "全部授权地区" if scope["all_regions"] else "部分授权地区"
        records.append(entry)
    return {"semanticFacts": records} if records else {}
