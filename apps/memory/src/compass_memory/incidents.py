"""信号只能生成提案。授权、执行和供给验证分别检查当前工作区及前置状态。"""

import json
import os
import urllib.request
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import TypeAdapter, ValidationError

from . import repository as repo
from .contracts import Edit, Search, Vector
from .governance import WS, lock, scrub
from .pipeline import content_hash

RULES = {
    "no_embedding": ("向量缺失", "backfill_embedding", "为生效条目补建索引"),
    "search_degraded": ("检索降级率超过一成", "backfill_embedding", "核实向量服务并补建索引"),
    "conflict": ("规则存在冲突", "patch_memory", "核对依据并修订冲突规则"),
    "correction": ("一周内反复纠偏", "patch_memory", "检查用户要求并修订规则"),
    "missed_alias": ("必要别名漏召", "patch_memory", "核实并修订别名"),
    "security": ("写入或清零异常", "purge_or_quarantine", "确认风险后隔离来源或清零"),
}


def signal(db, s, detector, target=None, run=None):
    if not target and not run:
        return
    title, action, todo = RULES[detector]
    # 空目标安全事件按来源任务聚合，避免把不相干的批次合到同一个授权。
    db.execute(
        """INSERT INTO memory_ops_incidents (
      code,tenant_id,workspace_id,severity,title,detector_name,ai_confidence,
      source_run_id,target_memory_id,action_kind,todo_action)
      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
      ON CONFLICT (tenant_id,workspace_id,target_memory_id,detector_name,
        (CASE WHEN target_memory_id IS NULL THEN source_run_id END)) WHERE phase<>'closed'
      DO UPDATE SET evidence_count=memory_ops_incidents.evidence_count+1,
      updated_at=statement_timestamp()""",
        (
            "INC-" + uuid4().hex[:12],
            s["tenant"],
            s["workspace"],
            "P1" if detector == "security" else "P2",
            title,
            detector,
            1 if detector == "no_embedding" else 0.85,
            run,
            target,
            action,
            todo,
        ),
    )


def diagnose(db, s):
    rows = db.execute(
        f"""SELECT id,source_run_id,embedding IS NULL missing,conflict_state
       FROM memory_items WHERE {WS} AND {repo.ACTIVE}""",
        s,
    ).fetchall()
    total = 0
    degraded = db.execute(
        f"""SELECT avg((outcome='degraded')::int)>.1 bad
        FROM memory_audit_events WHERE {WS} AND stage='search'
        AND created_at>now()-interval '1 hour'""",
        s,
    ).fetchone()["bad"]
    for item in rows:
        if item["missing"]:
            signal(
                db,
                s,
                "search_degraded" if degraded else "no_embedding",
                item["id"],
                item["source_run_id"],
            )
            total += 1
        if item["conflict_state"] == "suspected":
            signal(db, s, "conflict", item["id"], item["source_run_id"])
            total += 1
    # 只统计确认相关的事件，按当前生效后继和事件种类分组，重复投递不增加任务数。
    for row in db.execute(
        f"""WITH RECURSIVE versions AS (
        SELECT id,superseded_by,source_run_id,status FROM memory_items WHERE {WS}
      ), chain AS (
        SELECT id,id target,source_run_id FROM versions WHERE status='active'
        UNION SELECT v.id,c.target,c.source_run_id FROM chain c
          JOIN versions v ON v.superseded_by=c.id WHERE v.status='superseded'
      ), signals AS (
        SELECT c.target,c.source_run_id,
        CASE WHEN e.event_type='explicit_correction' THEN e.event_type ELSE e.reason_code END kind,
        CASE WHEN e.event_type='explicit_correction' THEN e.id::text ELSE e.run_id END token
        FROM memory_audit_events e JOIN chain c ON e.memory_id=c.id WHERE {WS}
        AND e.created_at>now()-interval '7 days' AND (e.event_type='explicit_correction'
        OR e.reason_code IN ('implicit_correction','adherence_ignored')))
      SELECT DISTINCT target,source_run_id FROM signals GROUP BY target,source_run_id,kind
      HAVING count(DISTINCT token)>=2""",
        s,
    ).fetchall():
        signal(db, s, "correction", row["target"], row["source_run_id"])
        total += 1
    return total


def agent_supply(s, row, item, embed):
    run = row["source_run_id"]
    if not run and row["action_kind"] != "backfill_embedding":
        # 手工规则没有原始对话，使用真实归属、原始标签和在线检索做对照。
        own = {**s, "user": item["user_id"]}
        preload = repo.preload(own, True)
        # 遗忘后标签已清空。清零回放以原件 ID 复核在线可见性，不能留存旧标签或原文。
        purge = row["action_kind"] == "purge_or_quarantine"
        text = str(item["id"]) if purge else (item["entity_tags"] or [item["content"][:80]])[0]
        matches = repo.search(own, Search.model_validate({"query": text, "mode": "hybrid"}))
        ids = {
            str(m.id)
            for m in [*preload.user_preferences, *preload.active_business_context, *matches.items]
        }
        if purge:
            from .search import detail

            try:
                with repo.connect() as db:
                    detail(db, own, item["id"], None)
                ids.add(str(item["id"]))
            except HTTPException as error:
                if error.status_code != 404:
                    raise
        return {"supplied_ids": sorted(ids), "query_fingerprint": content_hash(str((own, text)))}
    # 仅使用固定内部地址；从服务端读取身份。失败时整个授权事务回滚。
    url = os.getenv("AGENT_API_URL", "http://127.0.0.1:8102").rstrip("/")
    body = {
        "run_id": run,
        "user_id": item["user_id"] if item else None,
        "embedding_text": item["content"] if embed else None,
        "query": None if run else (item["entity_tags"] or [item["memory_type"]])[0],
    }
    headers = {
        "X-Compass-Internal-Token": os.environ["MEMORY_INTERNAL_TOKEN"],
        "Content-Type": "application/json",
        "X-Compass-Tenant-Id": s["tenant"],
        "X-Compass-Workspace-Id": s["workspace"],
        "X-Compass-User-Id": s["user"],
    }
    req = urllib.request.Request(
        url + "/internal/v1/memory-ops/supply-replay",
        data=json.dumps(body).encode(),
        headers=headers,
    )
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            req, timeout=8
        ) as resp:
            result = json.load(resp)
        if not result["query_fingerprint"] or not isinstance(result["supplied_ids"], list):
            raise ValueError
        return result
    except (OSError, ValueError, TypeError, KeyError):
        raise HTTPException(503, "replay_unavailable") from None


def decide(db, s, iid, action, body):
    lock(db, s)
    p = {**s, "iid": iid}
    row = db.execute(
        f"""SELECT * FROM memory_ops_incidents WHERE {WS} AND id=%(iid)s
        FOR UPDATE""",
        p,
    ).fetchone()
    if not row:
        raise HTTPException(404, "incident_not_found")
    required = {
        "review": "pending_review",
        "authorize": "pending_auth",
        "replay": "pending_verify",
        "close": "pending_verify",
    }
    if row["phase"] != required[action]:
        raise HTTPException(409, "invalid_transition")
    actor = s["user"]
    if actor.lower() in ("system", "agent", "service", "scheduler", "maintenance"):
        raise HTTPException(403, "human_required")
    now = datetime.now(UTC)
    ev = row["replay_evidence_json"]
    kind = row["action_kind"]
    target = row["target_memory_id"]
    history = {"action": action, "actor": actor, "at": now.isoformat()}
    if action == "review":
        if body.decision == "dismiss":
            row["phase"] = "closed"
        else:
            if not body.root_cause or not body.action_kind:
                raise HTTPException(422, "missing_proposal")
            if not target and body.action_kind != "purge_or_quarantine":
                raise HTTPException(422, "item_required")
            proposal = {}
            if body.action_kind == "patch_memory":
                if not body.proposal_json.content:
                    raise HTTPException(422, "missing_correction")
                proposal = body.proposal_json.model_dump(exclude_none=True, mode="json")
            row.update(
                phase="pending_auth",
                root_cause=body.root_cause,
                action_kind=body.action_kind,
                proposal_json=proposal,
                owner_user_id=actor,
                todo_action=body.todo_action or RULES[row["detector_name"]][2],
            )
            if target and row["detector_name"] == "conflict":
                db.execute(
                    f"""UPDATE memory_items SET conflict_state='confirmed'
                  WHERE {WS} AND id=%(target)s AND status='active'""",
                    {**s, "target": target},
                )
        row.update(reviewed_by=actor, reviewed_at=now)
    else:

        def current(identifier):
            return db.execute(
                f"""SELECT id,user_id,content,status,entity_tags,memory_type,version,
                embedding IS NOT NULL AS embedded FROM memory_items
                WHERE {WS} AND id=%(id)s""",
                {**s, "id": identifier},
            ).fetchone()

        old = current(target)
        before = {}
        if action == "authorize":
            if target and (not old or old["status"] != "active"):
                raise HTTPException(409, "target_changed")
            if target:
                before = agent_supply(s, row, old, kind == "backfill_embedding")
                ev.update(
                    old_ids=before["supplied_ids"],
                    fingerprint=before["query_fingerprint"],
                    was_missing=not old["embedded"],
                )
            else:
                if db.execute(
                    f"""SELECT 1 FROM memory_deletion_receipts WHERE {WS}
                    AND target_scope='run_batch' AND target_id=%(run)s""",
                    {**s, "run": row["source_run_id"]},
                ).fetchone():
                    raise HTTPException(409, "already_quarantined")
                ev.update(old_ids=[], unprotected=True)
            if kind == "patch_memory":
                if not row["proposal_json"]:
                    raise HTTPException(409, "proposal_expired")
                new = repo.revise(db, s, target, Edit(**row["proposal_json"]), admin=True)
                ev["new_id"] = str(new.id)
                row["proposal_json"] = {}
            elif kind == "backfill_embedding":
                try:
                    vector = TypeAdapter(Vector).validate_python(before.get("embedding"))
                except ValidationError:
                    raise HTTPException(503, "embedding_unavailable") from None
                db.execute(
                    f"""UPDATE memory_items SET embedding=%(vector)s::public.vector
                    WHERE {WS} AND id=%(id)s""",
                    {**s, "id": target, "vector": str(vector)},
                )
                ev["new_id"] = str(target)
            else:
                receipt = scrub(
                    db, s, target or row["source_run_id"], str(iid), "security", batch=not target
                )
                ev["receipt"] = receipt["receipt_code"]
                row.update(proposal_json={}, todo_action="原资料已清零")
            row.update(authorized_at=now, authorized_by=actor, phase="pending_verify")
        else:
            positive = kind != "purge_or_quarantine"
            candidate = current(ev["new_id"]) if positive else None
            if positive and (not candidate or candidate["status"] != "active"):
                raise HTTPException(409, "stale_candidate")
            if target:
                fresh = agent_supply(s, row, old, False)
                if fresh["query_fingerprint"] != ev["fingerprint"]:
                    raise HTTPException(409, "query_changed")
                available = fresh["supplied_ids"]
            else:
                available = []
            if kind == "patch_memory":
                check = ev["new_id"] in available and str(target) not in available
            elif kind == "backfill_embedding":
                check = candidate is not None and candidate["embedded"] and str(target) in available
            elif target:
                check = old["status"] == "deleted" and str(target) not in available
            else:
                check = not db.execute(
                    f"""SELECT 1 FROM memory_items WHERE {WS}
                    AND source_run_id=%(run)s AND status<>'deleted'""",
                    {**s, "run": row["source_run_id"]},
                ).fetchone()
            if action == "close":
                if not (row["baseline_reproduced"] and row["candidate_passed"] and check):
                    raise HTTPException(409, "replay_required")
                row["phase"] = "closed"
            elif body.mode == "baseline":
                history["mode"] = "baseline"
                row["baseline_reproduced"] = bool(
                    ev.get("unprotected")
                    or (
                        kind == "backfill_embedding"
                        and (ev["was_missing"] or str(target) not in ev["old_ids"])
                    )
                    or (kind != "backfill_embedding" and str(target) in ev["old_ids"])
                )
            else:
                history["mode"] = "candidate"
                ev["candidate_ids"] = available
                row["candidate_passed"] = bool(check)
    row["history_json"].append(history)
    for field in ("history_json", "proposal_json", "replay_evidence_json"):
        row[field] = Jsonb(row[field])
    return db.execute(
        f"""UPDATE memory_ops_incidents SET phase=%(phase)s,
        root_cause=%(root_cause)s,action_kind=%(action_kind)s,proposal_json=%(proposal_json)s,
        todo_action=%(todo_action)s,owner_user_id=%(owner_user_id)s,reviewed_by=%(reviewed_by)s,
        reviewed_at=%(reviewed_at)s,authorized_by=%(authorized_by)s,authorized_at=%(authorized_at)s,
        baseline_reproduced=%(baseline_reproduced)s,candidate_passed=%(candidate_passed)s,
        replay_evidence_json=%(replay_evidence_json)s,history_json=%(history_json)s,
        updated_at=statement_timestamp() WHERE {WS} AND id=%(iid)s RETURNING *""",
        {**row, **p},
    ).fetchone()
