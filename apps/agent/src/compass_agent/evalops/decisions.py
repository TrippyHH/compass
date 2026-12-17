"""Project business decisions in task order, independent of model/tool retry order."""

import json
from datetime import date, datetime, timedelta
from uuid import uuid5

from sqlalchemy import func, or_, select

from compass_agent.evalops.capture import metric_ref
from compass_agent.evalops.metric_checks import apply_offer, catalog_checks, verified_lookup
from compass_agent.models.errors import ModelError
from compass_agent.runtime.entities import (
    AgentAttempt,
    AgentCommand,
    AgentMessage,
    AgentStep,
    AgentWait,
)


def unpack(store, run_id, purpose, value):
    if value:
        try:
            return store.private.open(run_id, purpose, value)
        except ModelError:
            # The original encrypted record can be unavailable for older runs.
            pass
    return {}


def business_period(mark, timezone):
    try:
        start = date.fromisoformat(mark["start"])
        end = date.fromisoformat(mark["end"]) - timedelta(days=1)
        if end >= start and timezone:
            return {"from": start.isoformat(), "to": end.isoformat(), "timezone": timezone}
    except (ValueError, TypeError, KeyError, OverflowError):
        pass
    return None


def action(kind, run, step, stamp):
    return {
        "run_id": str(run),
        "step_id": str(step) if step else None,
        "type": kind,
        "at": stamp.isoformat() if isinstance(stamp, datetime) else stamp,
    }


def decisions(waits, store):
    events, offers = [], []
    for row in waits:
        detail = unpack(store, row.run_id, "proposal", row.private_proposal)
        semantic = detail.get("kind") == "semantic_choice"
        options = detail.get("options") or []
        if semantic:
            events.append(action("ask", row.run_id, row.step_id, row.created_at))
            metrics = [v for opt in options if (v := metric_ref(opt))]
            if metrics:
                offers.append(
                    {
                        "at": row.created_at,
                        "metrics": metrics,
                        "subject": detail.get("args", {}).get("mention"),
                        "ambiguous": True,
                        "defined": True if any(v.get("description") for v in options) else None,
                    }
                )
        if row.decided_at:
            if row.status == "approved" and semantic:
                item = next((q for q in options if q.get("id") == detail.get("choiceId")), None)
                events.append(
                    {
                        **action("choose", row.run_id, row.step_id, row.decided_at),
                        "metric": metric_ref(item),
                    }
                )
            if row.status in {"rejected", "expired"}:
                events.append(
                    action(
                        "reject" if row.status == "rejected" else "stop",
                        row.run_id,
                        row.step_id,
                        row.decided_at,
                    )
                )
    return events, offers


def read_batches(tx, store, ids):
    purposes = {}
    steps = tx.execute(
        select(AgentStep.run_id, AgentStep.id, AgentStep.node_key).where(
            AgentStep.run_id.in_(ids),
            AgentStep.kind == "model",
            AgentStep.accepted_attempt_id.is_not(None),
        )
    )
    for run_id, step_id, key in steps:
        path, sep, identifier = key.rpartition("/model:")
        if sep:
            name = f"answer/v2/batch/{path}/{identifier}"
            purposes[uuid5(run_id, "context:" + name)] = (name, step_id)
    if not purposes:
        return
    for row in tx.scalars(
        select(AgentMessage)
        .where(
            AgentMessage.run_id.in_(ids),
            AgentMessage.id.in_(purposes),
            AgentMessage.channel == "context",
        )
        .execution_options(yield_per=8)
    ):
        name, step_id = purposes[row.id]
        batch = unpack(store, row.run_id, name, row.private_content)
        for item in batch.get("semanticFacts", []):
            yield row.run_id, step_id, {**item, "settled": row.created_at}


def sql_events(tx, store, ids):
    # Keep business query attempts, including retries without a result. A tool
    # attempt's dispatched_at alone does not imply that the SQL statement ran.
    attempts = tx.scalars(
        select(AgentAttempt)
        .join(AgentStep, AgentStep.id == AgentAttempt.step_id)
        .where(
            AgentAttempt.run_id.in_(ids),
            AgentStep.kind == "tool",
            or_(
                AgentAttempt.receipt["businessQueries"].as_string().is_not(None),
                AgentStep.node_key.contains("/database:"),
            ),
        )
        .execution_options(yield_per=8)
    )
    for item in attempts:
        marks = item.receipt.get("businessQueries", [])
        result = unpack(store, item.run_id, "attempt-output", item.output_content).get("result")
        ref = result.get("id") if isinstance(result, dict) else None
        # Older accepted business results can still attest to the receipt,
        # without reconstructing a dispatch time or privilege from the tool name.
        if marks or (
            isinstance(result, dict)
            and ref
            and (result.get("source_ref") or {}).get("kind") in {"retail", "transient"}
        ):
            yield (
                item.run_id,
                item.step_id,
                {
                    "kind": "sql",
                    "attempt_id": str(item.id),
                    "at": item.created_at.isoformat(),
                    "dispatches": marks,
                    "receipt": ref,
                    "settled": item.finished_at,
                },
            )


def order_events(events, timezone):
    events.sort(key=lambda item: datetime.fromisoformat(item["at"]))
    stop = next(
        (
            datetime.fromisoformat(e["at"])
            for e in events
            if e["type"] in {"stop", "reject", "cancel"}
        ),
        None,
    )
    queries = []
    for seq, item in enumerate(events, 1):
        item["seq"] = seq
        if item["type"] != "query":
            continue
        record = item.pop("record")
        for mark in record["dispatches"] or [{}]:
            auth = mark.get("authorization") or ("denied" if record.get("denied") else None)
            when = mark.get("at") if auth == "allowed" else None
            queries.append(
                {
                    "action_seq": seq,
                    "attempt_id": record.get("attempt_id"),
                    "metric": record.get("metric"),
                    "authorization": auth,
                    "dispatched_at": when,
                    "after_stop": (stop is not None and datetime.fromisoformat(when) > stop)
                    if when
                    else None,
                    "period": business_period(mark, record.get("timezone") or timezone),
                    "scope": record.get("scope"),
                    "receipt_ref": record.get("receipt"),
                }
            )
    return queries


def history(tx, store, task, timezone):
    waits = tx.scalars(
        select(AgentWait)
        .where(AgentWait.run_id.in_(task.ids))
        .order_by(AgentWait.created_at, AgentWait.id)
    ).all()
    events, offers = decisions(waits, store)
    if any(row.status == "canceled" for row in task.runs):
        cancellations = dict(
            tx.execute(
                select(AgentCommand.run_id, func.min(AgentCommand.created_at))
                .where(AgentCommand.run_id.in_(task.ids), AgentCommand.kind == "cancel")
                .group_by(AgentCommand.run_id)
            ).all()
        )
        for row in task.runs:
            if row.status == "canceled":
                events.append(
                    action("cancel", row.id, None, cancellations.get(row.id, row.finished_at))
                )
    for run_id, step_id, item in (
        *read_batches(tx, store, task.ids),
        *sql_events(tx, store, task.ids),
    ):
        if item["kind"] == "resolve":
            offers.append({**item, "at": datetime.fromisoformat(item["at"])})
        else:
            if item.get("receipt") and item.get("settled"):
                task.receipt_times[run_id, item["receipt"]] = item["settled"]
            events.append({**action("query", run_id, step_id, item["at"]), "record": item})
    queries = order_events(events, timezone)
    first = next((event for event in events if event["type"] in {"ask", "query", "stop"}), None)
    cutoff = datetime.fromisoformat(first["at"]) if first else task.runs[-1].finished_at
    prior = [o for o in offers if o["at"] <= cutoff]
    steps = tx.execute(frame_window(task.root.id, cutoff)).all()
    frame = decision_frame(steps, store)
    return first, events, queries, frame, sorted(prior, key=lambda o: o["at"])


_WINDOW = 3


def frame_window(run_id, cutoff):
    # Select only IDs at both ends of the accepted root timeline before fetching blobs.
    # The run/ordinal index supports both directions. At most six distinct envelopes.
    ids = select(AgentStep.id).where(
        AgentStep.run_id == run_id,
        AgentStep.kind == "model",
        AgentStep.prepared_context.is_not(None),
        AgentStep.accepted_attempt_id.is_not(None),
        AgentStep.created_at <= cutoff,
        AgentStep.node_key.startswith("root/model:"),
    )
    ends = (
        ids.order_by(AgentStep.ordinal)
        .limit(_WINDOW)
        .union_all(ids.order_by(AgentStep.ordinal.desc()).limit(_WINDOW))
    )
    return (
        select(AgentStep.run_id, AgentStep.created_at, AgentStep.prepared_context)
        .where(AgentStep.id.in_(ends))
        .order_by(AgentStep.ordinal.desc())
    )


def decision_frame(steps, store):
    """Separate the authorized initial target lookup from the last decision context."""
    if not steps:
        return None
    opened = {}

    def load(index):
        if index not in opened:
            step = steps[index]
            opened[index] = unpack(store, step.run_id, "model-frame", step.prepared_context)
        return opened[index]

    current = load(0)
    if not current or current["receipt"].get("phase") == "identify":
        return None
    # Only a verified continuation may inherit the nearest self-contained prefix.
    visible = current
    if current["input"].get("continuationDigest"):
        for index in range(1, min(len(steps), _WINDOW)):
            earlier = load(index)
            if (
                not earlier
                or earlier["receipt"].get("phase") == "identify"
                or earlier["receipt"].get("semantic") != current["receipt"].get("semantic")
            ):
                break
            if not earlier["input"].get("continuationDigest"):
                if registry_data(earlier):
                    visible = earlier
                break
    lookups = []
    for index in range(len(steps) - 1, -1, -1)[:_WINDOW]:
        candidate = load(index)
        if (
            candidate.get("metricLookup")
            and candidate["receipt"].get("phase") != "identify"
            and (data := registry_data(candidate))
        ):
            lookups.append((candidate["metricLookup"], data))
    # Derived only in this read. The initial catalog never supplies the current
    # memory flags, visible definitions, or capture timestamp.
    return steps[0].created_at, {**current, "_visible": visible, "_lookups": lookups}


def registry_data(frame):
    # Only the compiler's fixed registry message is trusted. Never parse ordinary
    # chat messages as provenance, even if their content resembles a registry.
    kept = [
        item for item in frame["receipt"].get("selections", []) if item["decision"] == "selected"
    ]
    messages = frame["input"]["request"]["messages"]
    if len(kept) != len(messages):
        return {}
    message = next(
        (
            msg
            for msg, item in zip(messages, kept, strict=True)
            if item.get("kind") == "metric" and item.get("trust") == "dictionary"
        ),
        None,
    )
    if not message or message.get("role") != "user":
        return {}
    text = message.get("content") or ""
    try:
        data = json.loads(text)
    except (ValueError, TypeError, RecursionError):
        return {}
    if not isinstance(data, dict) or data.get("source") != "publishedSemanticRegistry":
        return {}
    resolution = data.get("authorized_resolution") or {}
    if not isinstance(resolution, dict) or resolution.get("status") != (
        frame["receipt"].get("semantic") or {}
    ).get("status"):
        return {}
    return data


def _catalog(data):
    resolution = data.get("authorized_resolution") or {}
    status = resolution.get("status")
    requested = {
        item["asset_id"] for item in data.get("requested_metrics", []) if item.get("asset_id")
    }
    relevant = set(resolution.get("candidate_ids") or ()) | requested
    metrics = [item for item in data.get("items", []) if item.get("asset_id") in relevant]
    if resolution.get("metric"):
        metrics.append(resolution["metric"])
    recovered = {ref["id"] for item in metrics if (ref := metric_ref(item))}
    known = relevant <= recovered and (
        status == "no_match"
        or (
            status in {"resolved", "unavailable_binding", "query_forbidden"}
            and metric_ref(resolution.get("metric")) is not None
        )
        or (
            status == "needs_clarification"
            and resolution.get("option_count") == len(set(resolution.get("candidate_ids") or ()))
            and bool(recovered)
        )
    )
    return resolution, metrics, known


def _initial_checks(frame, question, visible_data, prior):
    # Only the matching initial lookup can establish what existed in the registry.
    # A stale question marker must never be interpreted as a legacy untagged lookup.
    for lookup, data in frame.get("_lookups", ()):
        candidate = {"metricLookup": lookup}
        if verified_lookup(candidate, question) is not None:
            return catalog_checks(candidate, question, *_catalog(data), prior)
    source = frame.get("_visible", frame)
    if source.get("metricLookup") and verified_lookup(source, question) is None:
        return catalog_checks({}, question, {}, [], False, None)
    return catalog_checks(source, question, *_catalog(visible_data), prior)


def before_decision(frame, offers, features, question):
    selected, checks = {}, {}
    captured = None
    injected = None
    prior = None
    prior_confirmed = None
    known = False
    if frame:
        captured, current = frame
        receipt = current["receipt"]
        preload = receipt.get("memoryPreload") or {}
        if preload.get("status") in {"loaded", "budget_omitted", "security_blocked", "empty"}:
            injected = any(
                info.get("count")
                for key, info in preload.get("sections", {}).items()
                if key != "recent_user_focus" and isinstance(info, dict)
            )
        data = registry_data(current.get("_visible", current))
        resolution, metrics, known = _catalog(data)
        term = resolution.get("mention")
        confirmations = [
            item
            for item in data.get("owner_confirmed_meanings", [])
            if item.get("mention") and (item["mention"] == term or item["mention"] in question)
        ]
        prior_confirmed = bool(confirmations) if data else None
        for item in metrics:
            ref = metric_ref(item)
            if ref:
                selected[(ref["id"], ref["version"])] = ref
                if any(n.get("definition") == ref["name"] for n in confirmations):
                    prior = ref
        checks = _initial_checks(current, question, data, prior)
    else:
        checks = catalog_checks({}, question, {}, [], False, None)
    for detail in offers:
        metrics = detail.get("metrics")
        subject = detail.get("subject")
        if metrics:
            captured = max(detail["at"], captured) if captured else detail["at"]
            known = True
            for ref in metrics:
                selected[(ref["id"], ref["version"])] = ref
            if detail.get("prior"):
                prior, prior_confirmed = detail["prior"], True
            if subject:
                apply_offer(checks, frame[1] if frame else {}, question, detail)
    if checks:
        terms = [k for k, v in checks.items() if v["origin"] == "question"]
        inherited = all(item["origin"] == "context" for item in checks.values())
        features.update(
            involves_metric=True,
            metric_checks=list(checks.values()),
            mentions_metric=bool(terms) if terms or inherited else None,
            metric_terms=terms if terms or inherited else None,
        )
    if not frame and not offers:
        return None
    return {
        "captured_at": captured.isoformat() if captured else None,
        "visible_metrics": list(selected.values()) if known else None,
        "visible_metric_count": len(selected) if known else None,
        "default_metric": None,
        "has_prior_confirmation": prior_confirmed,
        "prior_metric": prior,
        "memory_injected": injected,
    }
