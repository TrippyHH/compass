"""投影与在线授权分离，数据库或导出故障不影响模型调用。"""

import json
import logging
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import BoundedSemaphore
from uuid import uuid4, uuid5

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from compass_agent.context_ops.crypto import encrypt_payload
from compass_agent.context_ops.entities import Badcase, DecisionSummary, SecurityEvent, Snapshot
from compass_agent.context_ops.replay import assemble
from compass_agent.context_runtime.source_access import assistant_message
from compass_agent.context_security.guard import derive_lineage
from compass_agent.settings import get_settings

logger = logging.getLogger(__name__)
queue = ThreadPoolExecutor(max_workers=2, thread_name_prefix="contextops")
slots = BoundedSemaphore(128)
diagnostics = Counter()


def cleanup(engine, now=None):
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(days=get_settings().compass_context_summary_ttl_days)
    with Session(engine) as tx, tx.begin():
        tx.execute(delete(DecisionSummary).where(DecisionSummary.created_at < cutoff))
        tx.execute(
            delete(Snapshot).where(
                Snapshot.expires_at <= now, ~Snapshot.snapshot_ref.in_(select(Badcase.snapshot_ref))
            )
        )


def failure(events):
    diagnostics["contextops_record_errors"] += 1
    # 不记录 SQL、异常消息或参数，安全规则仍可在日志中按步计数。
    for (kind, action, rule, _, _), count in events.items():
        logger.warning(
            json.dumps(
                {"event_type": kind, "action": action, "rule_code": rule, "hit_count": count}
            )
        )


def scores(cfg, trace, metrics):
    if not (
        trace
        and cfg.compass_observability_enabled
        and cfg.compass_langfuse_base_url
        and cfg.compass_langfuse_public_key
        and cfg.compass_langfuse_secret_key.get_secret_value()
    ):
        return
    try:
        with httpx.Client(
            base_url=cfg.compass_langfuse_base_url,
            timeout=1,
            trust_env=False,
            auth=(
                cfg.compass_langfuse_public_key,
                cfg.compass_langfuse_secret_key.get_secret_value(),
            ),
        ) as client:
            for key in ("compaction_ratio", "drop_rate", "security_blocked"):
                client.post(
                    "/api/public/scores",
                    json={"traceId": trace, "name": key, "value": metrics[key]},
                ).raise_for_status()
    except Exception:
        diagnostics["contextops_score_errors"] += 1


def persist(store, ctx, base, report, payload, events, metrics, refs, trust):
    cfg = store.source_settings or get_settings()
    now = datetime.now(UTC)
    with Session(store.engine) as tx, tx.begin():
        message = assistant_message(tx, base["run_id"])
        for ref in (message.source_refs if message else []) or []:
            if ref not in refs:
                refs.append(ref)
        encrypted, checksum = encrypt_payload(cfg.compass_model_encryption_key, payload)
        tx.add(
            Snapshot(
                **base,
                snapshot_ref=payload["snapshot_ref"],
                content_sha256=checksum,
                min_trust_level=trust,
                access_scope_json=refs,
                data_classification="restricted" if refs else "internal",
                ciphertext=encrypted,
                expires_at=now + timedelta(days=cfg.compass_context_snapshot_ttl_days),
            )
        )
        tx.add(DecisionSummary(**base, **report))
        for (kind, action, rule, source, level), count in events.items():
            tx.add(
                SecurityEvent(
                    **base,
                    actor_id=ctx.actor_user_id,
                    trace_id=report["trace_id"],
                    event_type=kind,
                    action=action,
                    rule_code=rule,
                    hit_count=count,
                    source_kind=source,
                    trust_level=level,
                    metadata_json={},
                )
            )
    scores(cfg, report["trace_id"], metrics)


def enqueue(events, *args):
    def write():
        try:
            persist(*args)
        except Exception:
            failure(events)
        finally:
            slots.release()

    if not slots.acquire(blocking=False):
        failure(events)
        return None
    try:
        return queue.submit(write)
    except Exception:
        slots.release()
        failure(events)
        return None


def record(store, ctx, run_id, call_id, receipt, checked, duration, root):
    try:
        return project(store, ctx, run_id, call_id, receipt, checked, duration, root)
    except Exception:
        failure(checked.events)
        return None


def project(store, ctx, run_id, call_id, receipt, checked, duration, root):
    trace = root.headers().get("X-Compass-Trace-Id") if root else None
    ref = "csnp_" + uuid4().hex
    base = dict(
        tenant_id=ctx.scope.tenant_id,
        workspace_id=ctx.scope.workspace_id,
        run_id=run_id,
        step_id=uuid5(run_id, "step:" + receipt["stepKey"]),
    )
    items = []
    decisions = []
    breakdown = {}
    budget = receipt["budget"]
    cost = 0
    pairs = list(zip(checked.items, receipt["selections"], strict=True))
    pairs.extend((i, {"decision": "omitted", "reason": reason}) for i, reason in checked.excluded)
    for i, s in pairs:
        blocked = i.item_id in checked.blocked
        kept = s["decision"] == "selected" and not blocked
        data = {
            "item_id": i.item_id,
            "kind": i.kind,
            "trust": i.trust,
            "group": i.group,
            "byte_bound": i.byte_bound,
            "required": i.required,
            "kept": kept,
            "blocked": blocked,
            "reason": "security" if blocked else s["reason"],
        }
        decisions.append(data)
        items.append({**data, "message": i.message.model_dump(mode="json", exclude_none=True)})
        by = breakdown.setdefault(i.kind, {"candidate": 0, "selected": 0})
        by["candidate"] += i.byte_bound
        if kept:
            cost += i.byte_bound
            by["selected"] += i.byte_bound
    opt = receipt.get("optimization", {})
    usage = opt.get("measuredUsage", {})
    before = usage.get("before", budget["before"])
    after = budget["after"]
    payload = {
        "snapshot_ref": ref,
        "items": items,
        "limit": budget["limit"],
        "overhead": max(0, after - cost),
        "policy_digest": receipt["policyDigest"],
        "prompt_generation": receipt["generation"],
    }
    if assembly := receipt.get("toolAssembly"):
        payload["toolAssembly"] = assembly
    funnel = assemble(payload, {})["funnel"]
    count = len(items)
    selected = funnel["window"]
    redacted = sum(n for (_, action, *_), n in checked.events.items() if action == "redact")
    metrics = {
        "snapshot_ref": ref,
        "candidate_count": count,
        "filtered_count": funnel["filtered"],
        "ranked_count": funnel["ranked"],
        "compacted_count": funnel["compacted"],
        **{
            f"trust_{level}_count": sum(i["trust"] == level for i in items)
            for level in ("managed", "actor", "dictionary", "observation")
        },
        "selected_count": selected,
        "security_blocked_count": len(checked.blocked),
        "redacted_count": redacted,
        "tokens_before": before,
        "tokens_after": after,
        "dropped_count": count - selected,
        "compaction_ratio": round(max(0, 1 - after / max(1, before)), 5),
        "drop_rate": round((count - selected) / max(1, count), 5),
        "security_blocked": int(bool(checked.blocked)),
        "policy_digest": receipt["policyDigest"],
    }
    if assembly and assembly.get("tool_search_active"):
        # 导出固定数值，目录名、检索词和服务地址均留在授权边界内。
        metrics.update(
            deferred_count=assembly["deferred_universe_count"],
            **{
                key: assembly[key]
                for key in (
                    "activated_deferred_count",
                    "saved_declaration_tokens",
                    "token_saving_ratio",
                )
            },
        )
    skill = receipt.get("skillTrace") or {}
    report = dict(
        skill_trigger_mode=skill.get("triggerMode", "none"),
        active_skill_ids=skill.get("active", []),
        skill_tokens=sum(skill.get("layerTokens", [])),
        call_id=call_id,
        trace_id=trace,
        snapshot_ref=ref,
        scene_id=receipt["scene"],
        task=receipt["task"],
        phase=receipt.get("toolPhase", receipt["phase"]),
        policy_digest=receipt["policyDigest"],
        prompt_generation=receipt["generation"],
        semantic_version=receipt.get("dictionaryDigest"),
        duration_ms=duration,
        tokens_candidate=before,
        tokens_selected=usage.get("selected", after),
        tokens_after_compaction=after,
        token_limit=budget["limit"],
        candidate_count=count,
        selected_count=selected,
        omitted_count=count - selected,
        security_blocked_count=len(checked.blocked),
        redacted_count=redacted,
        compaction_applied=bool(receipt["compactions"] or opt.get("summary")),
        status="compiled",
        source_breakdown_json=breakdown,
        funnel_json=funnel,
        # 新旧摘要共用 JSON 列，历史数组无需迁移。
        decisions_json={"items": decisions, "toolAssembly": assembly, "skillTrace": skill or None}
        if assembly or skill
        else decisions,
    )
    # 决策分数仅留在后端摘要，不进入模型消息、外部指标或工具回执。
    if memory := receipt.get("memoryTrace"):
        report["decisions_json"] = {
            "items": decisions,
            "toolAssembly": assembly,
            "skillTrace": skill or None,
            "memoryTrace": memory,
        }
    trust, access = derive_lineage([item for item, _ in pairs])
    refs = list(opt.get("sourceDeps", []))
    for dep in checked.dependencies:
        if dep not in refs:
            refs.append(dep)
    for entry in access:
        refs.append(
            {
                "kind": "metric_dictionary",
                "tenant": entry.tenant_id,
                "workspace": entry.workspace_id,
                "connection": entry.binding,
                "revision": int(entry.revision),
            }
        )
    enqueue(checked.events, store, ctx, base, report, payload, checked.events, metrics, refs, trust)
    return metrics, checked.events
