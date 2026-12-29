"""同一份有范围的运行事实驱动 UI、统计和 MCP。"""

from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from math import ceil
from statistics import mean
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import load_only

from compass_agent.context_ops.entities import DecisionSummary as Summary
from compass_agent.context_ops.entities import SecurityEvent
from compass_agent.models.errors import ModelError
from compass_agent.observability.privacy import tool_label
from compass_agent.runtime.entities import (
    AgentArtifact,
    AgentAttempt,
    AgentSession,
    AgentToolBinding,
)
from compass_agent.runtime.entities import AgentRun as Run
from compass_agent.runtime.entities import AgentStep as Step
from compass_agent.schemas import ContextNode, ContextRun
from compass_agent.settings import get_settings


def admin(ctx):
    return ctx.purpose == "contextops_admin"


def scoped(table, ctx):
    return (table.tenant_id == ctx.scope.tenant_id, table.workspace_id == ctx.scope.workspace_id)


def authorized(ctx, actor=None):
    filters = [*scoped(AgentSession, ctx), AgentSession.deleted_at.is_(None)]
    owner = actor if admin(ctx) else ctx.actor_user_id
    if owner:
        filters.append(AgentSession.owner_user_id == owner)
    return filters


def since(q):
    return datetime.now(UTC) - timedelta(days={"24h": 1, "7d": 7, "30d": 30}[q.window])


def elapsed(start, end):
    return max(0, int((end - start).total_seconds() * 1000)) if end and start else 0


def percentile(values):
    ordered = sorted(values)
    if not values:
        return None
    return dict(
        count=len(values),
        p50_ms=ordered[ceil(0.5 * len(values)) - 1],
        p95_ms=ordered[ceil(0.95 * len(values)) - 1],
        avg_ms=round(mean(values), 1),
    )


def ratio(n, d):
    return round(n / d, 5) if d else None


def decision_items(row):
    data = row.decisions_json
    return data["items"] if isinstance(data, dict) else data


def nodes_for(run, steps, records):
    from compass_agent.schemas import ToolAssemblyTrace

    result = []
    turn = 0
    for step, name, receipt in steps:
        row = records.get(step.id)
        tool = step.kind == "tool"
        status = (receipt or {}).get("toolStatus", step.status)
        if row:
            assembly = (
                row.decisions_json.get("toolAssembly")
                if isinstance(row.decisions_json, dict)
                else None
            )
            labels = {i["name"]: i["label"] for i in (assembly or {}).get("exposed", [])}

            def display(value, labels=labels):
                return labels.get(value, "外部工具") if value.startswith("mcp_") else value

            if assembly:
                assembly = {**assembly, "deferred": [display(n) for n in assembly["deferred"]]}
                for key in ("exposed", "excluded"):
                    assembly[key] = [
                        {**item, "name": display(item["name"])} for item in assembly[key]
                    ]
            turn += 1
            result.append(
                ContextNode(
                    step_id=step.id,
                    track="input",
                    stage="compile",
                    label="上下文装配",
                    turn=turn,
                    start_ms=max(0, elapsed(run.created_at, step.created_at) - row.duration_ms),
                    duration_ms=row.duration_ms,
                    tokens=row.tokens_after_compaction,
                    status=row.status,
                    snapshot_ref=row.snapshot_ref,
                    decisions=decision_items(row),
                    phase=row.phase,
                    exposed_tools=[display(n) for n in (receipt or {}).get("tools", [])],
                    skillTrace=row.decisions_json.get("skillTrace")
                    if isinstance(row.decisions_json, dict)
                    else None,
                    toolAssembly=ToolAssemblyTrace.model_validate(assembly) if assembly else None,
                    funnel=row.funnel_json,
                    sources={k: v["selected"] for k, v in row.source_breakdown_json.items()},
                    prompt_generation=row.prompt_generation,
                    semantic_version=row.semantic_version,
                    redacted=row.redacted_count,
                    blocked=row.security_blocked_count,
                )
            )
        if step.kind in {"group", "routing", "control"}:
            continue
        label = (
            tool_label(name)
            if tool and name
            else (row.task if row and row.phase == "identify" else step.kind)
        )
        stage = (
            "intent"
            if step.kind == "classifier"
            else "compile"
            if step.kind in {"history_summary", "history_select"}
            else "research"
            if tool or (row and row.phase in {"plan", "query", "analyze"})
            else "generate"
        )
        result.append(
            ContextNode(
                step_id=step.id,
                track="tool" if tool else "model",
                toolAssembly=None,
                stage=stage,
                label=label,
                turn=max(1, turn),
                start_ms=elapsed(run.created_at, step.created_at),
                duration_ms=elapsed(step.created_at, step.finished_at),
                tokens=None,
                status=status,
                snapshot_ref=None,
                decisions=[],
                funnel={},
                sources={},
                prompt_generation=None,
                semantic_version=None,
                redacted=0,
                blocked=0,
            )
        )
    return result


def dataset(tx, ctx, q, run_id=None):
    # 筛选命中 Run 后再取全链路，场景过滤不能丢掉同一 Run 的意图和工具节点。
    query = (
        select(Run, AgentSession.owner_user_id)
        .join(AgentSession, AgentSession.id == Run.session_id)
        .options(
            load_only(
                Run.id,
                Run.created_at,
                Run.finished_at,
                Run.status,
                Run.session_id,
                Run.active_ms,
                Run.reason_code,
                Run.ordinal,
            )
        )
        .where(*authorized(ctx, q.actor_id))
        .order_by(Run.created_at.desc(), Run.id)
    )
    if run_id:
        query = query.where(Run.id == run_id)
    else:
        query = query.where(Run.created_at >= since(q))
        if q.status:
            query = query.where(Run.status == q.status)
        if q.session_id:
            query = query.where(Run.session_id == q.session_id)
    match = select(Summary.run_id).where(*scoped(Summary, ctx))
    if q.policy_digest:
        match = match.where(Summary.policy_digest == q.policy_digest)
    if q.scene_id:
        match = match.where(Summary.scene_id == q.scene_id)
    if q.policy_digest or q.scene_id:
        query = query.where(Run.id.in_(match))
    pairs = tx.execute(query).all()
    if not pairs:
        return []
    ids = [r.id for r, _ in pairs]
    artifacts = set(tx.scalars(select(AgentArtifact.run_id).where(AgentArtifact.run_id.in_(ids))))
    records = defaultdict(dict)
    for row in tx.scalars(
        select(Summary)
        .where(*scoped(Summary, ctx), Summary.run_id.in_(ids))
        .order_by(Summary.created_at)
    ):
        records[row.run_id][row.step_id] = row
    steps = defaultdict(list)
    for step, name, receipt in tx.execute(
        select(Step, AgentToolBinding.original_name, AgentAttempt.receipt)
        .options(
            load_only(
                Step.id, Step.run_id, Step.kind, Step.status, Step.created_at, Step.finished_at
            )
        )
        .outerjoin(AgentToolBinding, Step.tool_binding_id == AgentToolBinding.id)
        .outerjoin(AgentAttempt, Step.accepted_attempt_id == AgentAttempt.id)
        .where(Step.run_id.in_(ids))
        .order_by(Step.ordinal)
    ):
        steps[step.run_id].append((step, name, receipt))
    result = []
    for run, owner in pairs:
        by_step = records[run.id]
        rows = list(by_step.values())
        nodes = nodes_for(run, steps[run.id], by_step)
        failures = []
        for node in nodes:
            if node.status == "empty":
                failures.append("retrieval_empty")
            elif node.status not in {
                "running",
                "pending",
                "completed",
                "compiled",
                "ok",
                "waiting",
            }:
                failures.append(node.label if node.track == "tool" else node.stage)
            if node.blocked:
                failures.append("security")
        if run.reason_code == "context_limit" or any(
            d["reason"] == "budget" for s in rows for d in decision_items(s)
        ):
            failures.append("budget")
        if run.status == "failed" and not failures:
            failures.append("run_failed")
        if q.failed_stage and q.failed_stage not in failures:
            continue
        if q.has_security_event is not None and q.has_security_event != any(
            s.security_blocked_count or s.redacted_count for s in rows
        ):
            continue
        last = next(
            (s for s in reversed(rows) if s.phase != "identify"), rows[-1] if rows else None
        )
        status = run.status
        outcome = status
        if status == "completed":
            outcome = "artifact" if run.id in artifacts else "text"
        # 会话名可能包含本人原始问题。跨用途排障仅使用不含问题正文的稳定标识。
        view = ContextRun(
            run_id=run.id,
            session_id=run.session_id,
            actor_id=owner,
            session_title="会话 " + str(run.session_id)[:8],
            created_at=run.created_at,
            status=status,
            step_count=len(nodes),
            scene_id=last.scene_id if last else "unknown",
            policy_digest=last.policy_digest if last else "",
            duration_ms=elapsed(run.created_at, run.finished_at) or run.active_ms,
            tokens=sum(s.tokens_after_compaction for s in rows),
            compressed=any(s.compaction_applied for s in rows),
            drop_rate=ratio(
                sum(s.omitted_count for s in rows), sum(s.candidate_count for s in rows)
            ),
            blocked=sum(s.security_blocked_count for s in rows),
            trace_id=last.trace_id if last else None,
            failures=failures,
            outcome=outcome,
        )
        result.append((view, nodes, rows))
    return result


def flow(tx, ctx, q, run_id):
    data = dataset(tx, ctx, q, run_id)
    if not data:
        raise ModelError("forbidden", 403)
    run, nodes, _ = data[0]
    cfg = get_settings()
    project = cfg.compass_langfuse_project_url.rstrip("/")
    link = None
    if (
        cfg.compass_observability_enabled
        and run.trace_id
        and project
        and urlsplit(project).scheme in {"http", "https"}
        and urlsplit(project).hostname in {"localhost", "127.0.0.1"}
    ):
        link = f"{project}/traces/{run.trace_id}"
    return dict(run=run, nodes=nodes, langfuse_url=link)


def query(tx, ctx, q, section):
    data = dataset(tx, ctx, q)
    runs = [view for view, _, _ in data]
    if section == "skills":
        return skill_overview(data, q)
    if section == "runs":
        end = q.cursor + q.limit
        return dict(
            runs=runs[q.cursor : end], total=len(runs), next_cursor=end if end < len(runs) else None
        )
    failures = Counter(f for r in runs for f in r.failures)
    hotspots = dict(failures.most_common(10))
    if section == "intents":
        times = defaultdict(list)
        sources = Counter()
        for run, nodes, rows in data:
            measured = [n.duration_ms for n in nodes if n.stage == "intent"]
            if not measured:
                continue
            times[run.scene_id].append(sum(measured))
            sources[
                next((r.task for r in reversed(rows) if r.phase == "identify"), "fallback")
            ] += 1
        return dict(
            distribution={k: percentile(v) for k, v in times.items()},
            classifiers=sources,
            recent=[r for r, nodes, _ in data if any(n.stage == "intent" for n in nodes)][
                : q.limit
            ],
        )
    if section == "anomalies":
        stages = defaultdict(list)
        for _, nodes, _ in data:
            for n in nodes:
                stages[n.stage].append(n.duration_ms)
        return dict(
            failures=hotspots,
            stages={k: percentile(v) for k, v in stages.items()},
            recent=[r for r in runs if r.failures][: q.limit],
        )
    turns = list(Counter(r.session_id for r in runs).values())
    rows = [row for _, _, group in data for row in group]
    tokens = Counter()
    for row in rows:
        for key, v in row.source_breakdown_json.items():
            tokens[key] += v["selected"]
    security = Counter()
    if runs:
        for kind, hits in tx.execute(
            select(SecurityEvent.event_type, SecurityEvent.hit_count).where(
                *scoped(SecurityEvent, ctx),
                SecurityEvent.run_id.in_([r.run_id for r in runs]),
                SecurityEvent.action.in_(["deny", "block", "redact", "strip", "isolate"]),
            )
        ):
            security[kind] += hits

    def success(flag):
        terminal = [
            r
            for r in runs
            if r.compressed == flag and r.status in {"completed", "failed", "canceled"}
        ]
        return ratio(sum(r.status == "completed" for r in terminal), len(terminal))

    searches = [
        node
        for _, nodes, _ in data
        for node in nodes
        if node.track == "tool" and node.label == "tool_search"
    ]
    savings = [
        node.tool_assembly.token_saving_ratio
        for _, nodes, _ in data
        for node in nodes
        if node.tool_assembly and node.tool_assembly.tool_search_active
    ]
    return dict(
        tool_search_run_count=sum(
            any(n.track == "tool" and n.label == "tool_search" for n in nodes)
            for _, nodes, _ in data
        ),
        tool_search_call_count=len(searches),
        tool_search_hit_rate=ratio(sum(n.status == "ok" for n in searches), len(searches)),
        tool_search_saving_rate=ratio(sum(savings), len(savings)),
        session_count=len(turns),
        run_count=len(runs),
        avg_turns=round(mean(turns), 2) if turns else None,
        min_turns=min(turns, default=None),
        max_turns=max(turns, default=None),
        avg_search_turns=ratio(
            sum(n.track == "tool" and n.stage == "research" for _, nodes, _ in data for n in nodes),
            len(runs),
        ),
        turn_completion_breakdown=Counter(r.status for r in runs),
        terminal_outcome_counts=Counter(r.outcome for r in runs),
        drop_rate=ratio(sum(s.omitted_count for s in rows), sum(s.candidate_count for s in rows)),
        source_tokens=tokens,
        compressed_success=success(True),
        uncompressed_success=success(False),
        preparation_ratio=ratio(sum(s.duration_ms for s in rows), sum(r.duration_ms for r in runs)),
        duration=percentile([r.duration_ms for r in runs]),
        failures=hotspots,
        security=security,
        actors=sorted({r.actor_id for r in runs}) if admin(ctx) else [],
        scenes=sorted({r.scene_id for r in runs if r.policy_digest}),
        policies=sorted({r.policy_digest for r in runs if r.policy_digest}),
    )


def skill_overview(data, q):
    # dataset 已经按租户、工作区和本人权限过滤。每个 Run 只取最后一份累积快照。
    groups = defaultdict(list)
    triggers = Counter()
    funnel = [0] * 4
    tokens = [0] * 3
    sizes = [0] * 3
    issues = []
    rates = []
    passed = artifacts = 0
    for run, nodes, rows in data:
        steps = [n for n in nodes if n.skill_trace]
        skill = steps[-1].skill_trace if steps else None
        if q.skill_id and (not skill or q.skill_id not in skill.eligible):
            continue
        active = skill.active if skill else []
        if q.skill_id:
            active = [key for key in active if key == q.skill_id]
        for key in active or ["none"]:
            groups[key].append((run, skill, rows))
        if not skill:
            continue
        funnel[0] += int(bool(skill.eligible))
        funnel[1] += int(bool(active))
        funnel[2] += int(bool(active and skill.readRefs))
        funnel[3] += int(
            bool(
                active
                and skill.readRefs
                and skill.completion == "passed"
                and not skill.completionRetried
            )
        )
        if active:
            triggers[skill.triggerMode] += len(active)
            # 聚合时每条运行只计一次，不能将同一上下文中重复出现的激活状态多次相加。
            artifacts += skill.artifacts
            passed += int(skill.completion == "passed" and not skill.completionRetried)
            rates.append(min(1, sum(r.skill_tokens for r in rows) / max(run.tokens, 1)))
        for i in range(3):
            tokens[i] += skill.layerTokens[i]
            sizes[i] += skill.layerBytes[i]
        if active:
            for reason, flag in (
                ("补证", skill.completionRetried),
                (
                    "误触发",
                    run.scene_id in {"SC-01", "SC-33", "SC-37", "SC-39"}
                    and skill.triggerMode == "model_auto",
                ),
                ("超步数", run.outcome == "max_steps" or "max_steps" in run.failures),
                ("异常", run.status in {"failed", "blocked"}),
            ):
                if flag:
                    step = next(
                        (n for n in steps if n.skill_trace and n.skill_trace.completionRetried),
                        steps[-1],
                    )
                    issues.append(
                        dict(
                            runId=str(run.run_id),
                            scene=run.scene_id,
                            reason=reason,
                            stepId=str(step.step_id),
                        )
                    )
    stats = []
    for key, group in groups.items():
        stats.append(
            dict(
                id=key,
                runs=len(group),
                avgMs=mean(r.duration_ms for r, _, _ in group),
                avgSteps=mean(r.step_count for r, _, _ in group),
                avgTokens=mean(r.tokens for r, _, _ in group),
                cacheRate=ratio(
                    sum(x.cache_hit_tokens or 0 for _, _, rows in group for x in rows),
                    sum(r.tokens for r, _, _ in group),
                )
                or 0,
                retries=sum(1 for _, s, _ in group if s and s.completionRetried),
                artifacts=sum(s.artifacts for _, s, _ in group if s),
            )
        )
    return dict(
        avgSkillTokenRate=mean(rates) if rates else 0,
        firstPassRate=ratio(passed, len(rates)) or 0,
        artifactCount=artifacts,
        activations=sum(triggers.values()),
        triggers=dict(triggers),
        funnel=funnel,
        layerTokens=tokens,
        layerBytes=sizes,
        skills=stats,
        issues=issues[: q.limit],
    )
