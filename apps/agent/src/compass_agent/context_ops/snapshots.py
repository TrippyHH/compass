"""只读展示、样本固化和离线回放共用同一个复权与审计入口。"""

import re
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from compass_agent.context_ops.crypto import decrypt_payload
from compass_agent.context_ops.entities import Badcase, DecisionSummary, SecurityEvent, Snapshot
from compass_agent.context_ops.queries import admin, authorized, scoped, since
from compass_agent.context_ops.replay import assemble, compare
from compass_agent.context_runtime import source_access
from compass_agent.context_security.redactor import storage_value
from compass_agent.models.errors import ModelError
from compass_agent.runtime.entities import AgentRun, AgentSession
from compass_agent.schemas import ContextBadcaseView, ContextEvent
from compass_agent.settings import get_settings


def require_admin(ctx):
    if not admin(ctx):
        raise ModelError("forbidden", 403)


def audit(store, ctx, kind, target, allowed, row=None):
    # 单独提交，后续解密或响应失败不回滚访问记录。未知引用不进入日志。
    try:
        with Session(store.engine) as tx, tx.begin():
            tx.add(
                SecurityEvent(
                    tenant_id=ctx.scope.tenant_id,
                    workspace_id=ctx.scope.workspace_id,
                    actor_id=ctx.actor_user_id,
                    event_type=kind,
                    action="allow_audit" if allowed else "deny",
                    rule_code="mcp_read" if kind == "mcp_queried" else "snapshot_read",
                    target_ref=target,
                    hit_count=1,
                    metadata_json={},
                    run_id=row.run_id if row is not None else None,
                    step_id=row.step_id if row is not None else None,
                )
            )
    except Exception:
        raise ModelError("unavailable", 503) from None


def open_snapshot(store, ctx, ref, *, sample=None):
    if sample is not None:
        require_admin(ctx)
    with Session(store.engine) as tx:
        row = tx.scalar(
            select(Snapshot)
            .join(AgentRun, AgentRun.id == Snapshot.run_id)
            .join(AgentSession, AgentSession.id == AgentRun.session_id)
            .where(*authorized(ctx), *scoped(Snapshot, ctx), Snapshot.snapshot_ref == ref)
        )
    target = ref if re.fullmatch(r"csnp_[a-f0-9]{32}", ref) else None
    if row is None:
        audit(store, ctx, "snapshot_denied", target, False)
        raise ModelError("forbidden", 403)
    if row.expires_at.replace(tzinfo=UTC) <= datetime.now(UTC) and sample is None:
        audit(store, ctx, "snapshot_denied", target, False, row)
        raise ModelError("snapshot_expired_or_revoked", 409)
    try:
        permitted = source_access.allows(
            store,
            ctx.model_copy(update={"purpose": "chat"}),
            row.access_scope_json,
            raise_unavailable=True,
        )
    except Exception:
        audit(store, ctx, "snapshot_denied", target, False, row)
        raise ModelError("source_authorization_unavailable", 503) from None
    if not permitted:
        audit(store, ctx, "snapshot_denied", target, False, row)
        raise ModelError("forbidden", 403)
    audit(store, ctx, "snapshot_viewed", target, True, row)
    try:
        payload = decrypt_payload(
            (store.source_settings or get_settings()).compass_model_encryption_key, row
        )
    except Exception:
        raise ModelError("unavailable", 503) from None
    return dict(
        snapshot_ref=ref,
        content_sha256=row.content_sha256,
        min_trust_level=row.min_trust_level,
        data_classification=row.data_classification,
        source_count=len(row.access_scope_json),
        payload=payload,
    )


def create(store, ctx, body):
    require_admin(ctx)
    with Session(store.engine) as tx:
        summary = tx.scalar(
            select(DecisionSummary).where(
                *scoped(DecisionSummary, ctx),
                DecisionSummary.run_id == body.run_id,
                DecisionSummary.step_id == body.step_id,
            )
        )
    if not summary or not summary.snapshot_ref:
        raise ModelError("forbidden", 403)
    snap = open_snapshot(store, ctx, summary.snapshot_ref)
    with Session(store.engine) as tx, tx.begin():
        case = Badcase(
            tenant_id=ctx.scope.tenant_id,
            workspace_id=ctx.scope.workspace_id,
            created_by=ctx.actor_user_id,
            run_id=body.run_id,
            step_id=body.step_id,
            snapshot_ref=summary.snapshot_ref,
            scene_id=summary.scene_id,
            root_cause_category=body.root_cause_category,
            title=storage_value(body.title)[:160],
            note=storage_value(body.note)[:1000] if body.note else None,
            policy_digest=summary.policy_digest,
            prompt_generation=summary.prompt_generation,
            semantic_version=summary.semantic_version,
            baseline_metrics_json=assemble(snap["payload"], {}),
            status="open",
        )
        tx.add(case)
        tx.flush()
        return ContextBadcaseView.model_validate(case, from_attributes=True)


def replay(store, ctx, identifier, body):
    require_admin(ctx)
    with Session(store.engine) as tx:
        case = tx.scalar(select(Badcase).where(*scoped(Badcase, ctx), Badcase.id == identifier))
    if not case:
        raise ModelError("forbidden", 403)
    snap = open_snapshot(store, ctx, case.snapshot_ref, sample=case)
    result = compare(snap["payload"], body.override.model_dump(exclude_none=True))
    if result["baseline"] != case.baseline_metrics_json:
        raise ModelError("snapshot_expired_or_revoked", 409)
    return result


def cases(tx, ctx, q):
    require_admin(ctx)
    stmt = select(Badcase).where(*scoped(Badcase, ctx))
    for key in ("scene_id", "root_cause_category", "policy_digest"):
        if value := getattr(q, key):
            stmt = stmt.where(getattr(Badcase, key) == value)
    rows = tx.scalars(stmt.order_by(Badcase.created_at.desc()).offset(q.cursor).limit(q.limit))
    return {"badcases": [ContextBadcaseView.model_validate(r, from_attributes=True) for r in rows]}


def events(tx, ctx, q):
    require_admin(ctx)
    stmt = select(SecurityEvent).where(
        *scoped(SecurityEvent, ctx), SecurityEvent.created_at >= since(q)
    )
    for key in ("actor_id", "event_type", "action"):
        if value := getattr(q, key):
            stmt = stmt.where(getattr(SecurityEvent, key) == value)
    rows = tx.scalars(
        stmt.order_by(SecurityEvent.created_at.desc(), SecurityEvent.id)
        .offset(q.cursor)
        .limit(q.limit + 1)
    ).all()
    return {
        "events": [ContextEvent.model_validate(r, from_attributes=True) for r in rows[: q.limit]],
        "next_cursor": q.cursor + q.limit if len(rows) > q.limit else None,
    }
