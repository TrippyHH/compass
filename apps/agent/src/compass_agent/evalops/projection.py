"""Case v2 fields. Never return a session projection or opaque private payload here."""

from sqlalchemy import func, select

from compass_agent import schemas as dto
from compass_agent.context_ops.entities import ContextDecisionSummary
from compass_agent.evalops.decisions import before_decision, history
from compass_agent.evalops.scenarios import classify_scenarios
from compass_agent.models.entities import ModelCall
from compass_agent.runtime.entities import AgentMessage, AgentRun, ModelAttempt

PENDING = (
    "scenarios scenario_source requested_outputs follow_up involves_metric mentions_metric "
    "metric_terms specifies_definition period_given scope_given metric_checks domain difficulty "
    "tool_dependency context_dependency memory_dependency skill_dependency subsystems "
    "environment risk dimensions family_id"
).split()


def _selected_skills(command, submission):
    selection = (command.get("constraints") or {}).get("toolSelection") or {}
    ids = selection.get("skillIds")
    flags = submission.get("prefill_ids")
    known = (
        submission.get("skill_sources_known") is True
        and isinstance(flags, list)
        and all(isinstance(key, str) and key.strip() for key in flags)
    )
    # Agent stores canonical builtin IDs. The Web snapshot predates that normalization.
    prefilled = {key.removeprefix("builtin:") for key in flags} if known else set()
    if ids is None:
        # The composer explicitly submits an empty flag list when no skill was selected.
        if not known or prefilled:
            return None, None
        ids = []
    if not isinstance(ids, list) or any(not isinstance(key, str) or not key.strip() for key in ids):
        return None, None
    if not ids:
        return [], "none"
    known = known and prefilled.issubset(key.removeprefix("builtin:") for key in ids)
    skills = []
    for key in dict.fromkeys(ids):
        source = "prefill" if key.removeprefix("builtin:") in prefilled else "manual"
        skills.append({"id": key, "name": None, "source": source if known else None})
    choices = {s["source"] for s in skills}
    if {"manual", "prefill"} <= choices:
        return skills, "mixed"
    return skills, None if None in choices else next(iter(choices))


def features_for(command, submission, environment):
    features = dict.fromkeys(PENDING)
    for key in ("input_mode", "entry", "device_type", "departments"):
        features[key] = submission.get(key)
    if features["departments"]:
        features["departments"] = list({d["id"]: d for d in features["departments"]}.values())
    features["tenant_name"] = submission.get("tenant_name") or environment.get("tenantName")
    features["workspace_name"] = submission.get("workspace_name") or environment.get(
        "workspaceName"
    )
    features["model_selection"] = (command.get("selection") or {}).get("mode")
    features["skills"], features["skill_selection"] = _selected_skills(command, submission)
    return features


def observations(tx, task):
    summaries = tx.scalars(
        select(ContextDecisionSummary)
        .where(ContextDecisionSummary.run_id.in_(task.ids))
        .order_by(ContextDecisionSummary.created_at, ContextDecisionSummary.id)
    ).all()
    active, links = {}, []
    for item in summaries:
        link = {"run_id": str(item.run_id), "step_id": str(item.step_id)}
        for key in ("prompt_generation", "semantic_version", "trace_id", "snapshot_ref"):
            if value := getattr(item, key):
                link[key] = str(value)
        links.append(link)
        for key in item.active_skill_ids:
            if key:
                trigger = (
                    "selected"
                    if item.skill_trigger_mode == "slash_manual"
                    else item.skill_trigger_mode
                )
                active.setdefault(
                    key, {"id": key, "name": None, "source": trigger if trigger != "none" else None}
                )
    sent = tx.scalar(
        select(func.count(ModelAttempt.id))
        .join(ModelCall, ModelCall.call_id == ModelAttempt.call_id)
        .where(
            ModelCall.run_id.in_(task.ids),
            ModelAttempt.origin == "live",
            ModelAttempt.sent.is_(True),
        )
    )
    observed = {
        "goal_status": task.goal.status if task.goal else "none",
        "activated_skills": list(active.values()) if summaries else None,
        "board_created": True if task.boards else None,
        "board_published": any(b.published_at or b.status == "published" for b in task.boards)
        if task.boards
        else None,
    }
    return observed, {
        "links": links,
        "model_calls": sent,
        "elapsed_ms": max(
            0, int((task.runs[-1].finished_at - task.root.created_at).total_seconds() * 1000)
        ),
    }


def outcome(tx, last):
    assistant = tx.scalar(
        select(AgentMessage).where(
            AgentMessage.run_id == last.id,
            AgentMessage.channel == "conversation",
            AgentMessage.role == "assistant",
        )
    )
    content = assistant.public_content if assistant else {}
    delivered = bool((content or {}).get("text", "").strip()) and assistant.status == "completed"
    return {
        "status": last.status,
        "reason": last.reason_code,
        "ended_at": last.finished_at.isoformat(),
        "delivery": "delivered" if delivered else "not_delivered" if assistant else None,
        "answer_ref": str(assistant.id) if delivered else None,
        "result_refs": (content or {}).get("artifactIds") if delivered else None,
    }


def nulls(value, path=""):
    if value is None:
        yield path
    elif isinstance(value, (list, dict)):
        for k, v in value.items() if isinstance(value, dict) else enumerate(value):
            yield from nulls(v, f"{path}/{k}")


def reasons(data):
    result = dict.fromkeys(nulls(data), "not_collected")
    features = data["features"]
    if features["scenarios"] is None:
        result["/features/scenarios"] = "unknown"
        result["/features/scenario_source"] = "unknown"
    checks = features["metric_checks"]
    if checks or (data["before"] or {}).get("visible_metric_count") is not None:
        for field in ("mentions_metric", "metric_terms", "involves_metric", "metric_checks"):
            if features[field] is None:
                result[f"/features/{field}"] = "unknown"
    for i, check in enumerate(checks or []):
        for field in ("metric_exists", "executable"):
            if check[field] is None:
                result[f"/features/metric_checks/{i}/{field}"] = "unknown"
    if data["before"] and data["before"]["has_prior_confirmation"] is False:
        result["/before/prior_metric"] = "not_applicable"
    if data["outcome"]["delivery"] == "not_delivered":
        result.update(
            {"/outcome/answer_ref": "not_applicable", "/outcome/result_refs": "not_applicable"}
        )
    for i, item in enumerate(data["queries"] or ()):
        if item["authorization"] == "denied" and not item["dispatched_at"]:
            for key in ("dispatched_at", "after_stop", "receipt_ref"):
                if item[key] is None:
                    result[f"/queries/{i}/{key}"] = "not_applicable"
    return result


def source(tx, store, task, summary):
    root = task.root
    last = task.runs[-1]
    environment = (
        tx.scalar(
            select(AgentRun.config_snapshot["promptEnvironment"]).where(AgentRun.id == root.id)
        )
        or {}
    )
    features = features_for(root.command, root.submission or {}, environment)
    first, actions, queries, frame, offers = history(tx, store, task, environment.get("timezone"))
    before = before_decision(frame, offers, features, summary.question)
    features["scenarios"], features["scenario_source"] = classify_scenarios(
        summary.question, features["metric_checks"]
    )
    observed, diag = observations(tx, task)
    chosen = next(
        (q["metric"] for q in reversed(queries) if q["receipt_ref"] and q["metric"]), None
    )
    data = {
        "source_ref": {
            "kind": "run",
            "task_id": root.id,
            "run_ids": task.ids,
            "revision": task.revision,
        },
        "scene_id": summary.scene_id,
        "question": summary.question,
        "features": features,
        "before": before,
        "observed": observed,
        "actions": actions or None,
        "queries": queries or None,
        "first_business_action": first["type"] if first else None,
        "selected_metric": chosen,
        "outcome": outcome(tx, last),
        "observability": diag,
    }
    return dto.EvalSource.model_validate({**data, "missing": reasons(data)})
