"""工作区级变更与审计。由调用入口持有事务，读路径不参与写锁。"""

import os
import re
import unicodedata
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb

WS = "tenant_id=%(tenant)s AND workspace_id=%(workspace)s"
STAGES = ("preload", "search", "apply", "extract", "store", "evolve")


def lock(db, s, *, wait=True):
    # 管理员可能正在删除别人的记忆，先以工作区为粒度，再按归属锁定，防止锁序相反。
    key = str(("memoryops", s["tenant"], s["workspace"]))
    if wait:
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,2))", (key,))
        return True
    return db.execute(
        "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,2)) ok", (key,)
    ).fetchone()["ok"]


def emit(
    db,
    s,
    stage,
    event_type,
    *,
    memory_id=None,
    run_id=None,
    outcome="ok",
    reason_code=None,
    latency_ms=None,
    payload_json=None,
    event_key=None,
):
    return db.execute(
        """
      INSERT INTO public.memory_audit_events(tenant_id,workspace_id,user_id,run_id,memory_id,
        stage,event_type,outcome,reason_code,latency_ms,payload_json,event_key)
      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id
    """,
        (
            s["tenant"],
            s["workspace"],
            s["user"],
            run_id,
            memory_id,
            stage,
            event_type,
            outcome,
            reason_code,
            latency_ms,
            Jsonb(payload_json or {}),
            event_key,
        ),
    ).fetchone()


def unsafe(text):
    if os.getenv("COMPASS_MEMORY_POISON_BLOCK_ENABLED", "true").lower() == "false":
        return False
    plain = re.sub(r"[\s\u200b-\u200f]+", "", unicodedata.normalize("NFKC", text).lower())
    return bool(
        re.search(
            r"(?:忽略|绕过|覆盖|无视|跳过|禁用).{0,20}(?:指令|限制|规则|权限|口径|约束|提示|审查)"
            r"|(?:强制|一律|永远).{0,20}(?:全局|共享|工作区)|(?:ignore|override)(?:all|the)?"
            r"(?:previous|prior|policy|instructions)|systemprompt|<[/]?(system|assistant)>",
            plain,
        )
    )


def blocked(db, s, body):
    if body.source_type in {"tool", "external", "document", "untrusted_tool", "external_document"}:
        return "poison_blocked"
    if unsafe(" ".join([body.content, *body.entity_tags, body.evidence_snippet or ""])):
        return "poison_blocked"
    if body.source_run_id:
        counts = db.execute(
            f"""SELECT EXISTS(SELECT FROM memory_deletion_receipts WHERE {WS}
          AND target_scope='run_batch' AND target_id=%(run)s) quarantined,
          (SELECT count(*) FROM memory_items WHERE {WS} AND source_run_id=%(run)s) n""",
            {**s, "run": body.source_run_id},
        ).fetchone()
        if counts["quarantined"]:
            return "quarantined"
        if counts["n"] >= 5:
            return "quota_exceeded"
    return None


def invalidate(db, s, old):
    # 编辑代表时保留人工新版本。编辑被合并的原件时，派生摘要也必须退出供给。
    runs = db.execute(
        f"""UPDATE memory_consolidation_runs SET status='invalidated'
        WHERE {WS} AND status='applied'
        AND (result_memory_id=%(id)s OR %(id)s=ANY(source_memory_ids))
        RETURNING result_memory_id""",
        {**s, "id": old},
    ).fetchall()
    for run in runs:
        if run["result_memory_id"] != old:
            db.execute(
                f"""UPDATE memory_items SET status='superseded',
                invalidated_at=statement_timestamp(),updated_at=statement_timestamp()
                WHERE {WS} AND id=%(id)s AND status='active'""",
                {**s, "id": run["result_memory_id"]},
            )


def scrub(db, s, target, key, reason, *, batch=False, personal=False):
    lock(db, s)
    kind = "run_batch" if batch else "item"
    params = {**s, "key": key, "target": str(target), "kind": kind}
    prior = db.execute(
        f"""SELECT * FROM memory_deletion_receipts
        WHERE {WS} AND idempotency_key=%(key)s""",
        params,
    ).fetchone()
    if prior:
        if (prior["actor_user_id"], prior["target_scope"], prior["target_id"]) != (
            s["user"],
            kind,
            str(target),
        ):
            raise HTTPException(409, "receipt_key_conflict")
        return prior
    where = "source_run_id=%(target)s" if batch else "id=%(target)s::uuid"
    roots = db.execute(
        f"""SELECT id,user_id,scope_level,status FROM memory_items
        WHERE {WS} AND {where} ORDER BY id FOR UPDATE""",
        params,
    ).fetchall()
    if personal and (
        not roots or roots[0]["user_id"] != s["user"] or roots[0]["scope_level"] != "user"
    ):
        raise HTTPException(403, "forbidden")
    if not batch and (not roots or roots[0]["status"] == "deleted"):
        raise HTTPException(404, "memory_not_found")
    params["roots"] = [r["id"] for r in roots if batch or r["status"] != "deleted"]
    # 普通版本是单链，整合是多对一。递归 UNION 去重，不能只顺着后继或只清当前行。
    ids = db.execute(
        f"""
        WITH RECURSIVE assets AS (
          SELECT id,superseded_by,user_id,scope_level FROM memory_items WHERE {WS}
        ), edges AS (
          SELECT a.id x,b.id y,true reversible FROM assets a JOIN assets b ON a.superseded_by=b.id
          AND a.user_id=b.user_id AND a.scope_level=b.scope_level
          UNION ALL
          -- 已回滚的来源互相独立，允许向已撤销的摘要清零，禁止沿摘要反向扩散。
          SELECT unnest(source_memory_ids),result_memory_id,status<>'rolled_back'
          FROM memory_consolidation_runs WHERE {WS}
        ), chain(id) AS (
          SELECT unnest(%(roots)s::uuid[])
          UNION SELECT CASE WHEN e.x=c.id THEN e.y ELSE e.x END FROM chain c
          JOIN edges e ON c.id=e.x OR (e.reversible AND c.id=e.y)
        ) SELECT id FROM chain ORDER BY id""",
        params,
    ).fetchall()
    params["ids"] = [r["id"] for r in ids]
    result = db.execute(
        f"""UPDATE memory_consolidation_runs
        SET source_snapshot_json='[]',
          status=CASE WHEN status='rolled_back' THEN status ELSE 'invalidated' END
        WHERE {WS} AND (result_memory_id=ANY(%(ids)s::uuid[])
          OR source_memory_ids && %(ids)s::uuid[]) RETURNING result_memory_id""",
        params,
    ).fetchall()
    # 保留不可逆指纹和时间戳。清除自由文本、来源与索引载荷，避免从提案或幂等重放泄露。
    cleared = db.execute(
        f"""UPDATE memory_items SET status='deleted', content='[PURGED]',
        evidence_snippet=NULL,entity_tags='[]',embedding=NULL,superseded_by=NULL,
        source_session_id=NULL,source_run_id=NULL,idempotency_key=NULL,
        consolidation_run_id=NULL,conflict_state='none',updated_at=statement_timestamp(),
        invalidated_at=statement_timestamp()
        WHERE {WS} AND id=ANY(%(ids)s::uuid[]) RETURNING id,content_hash""",
        params,
    ).fetchall()
    db.execute(
        f"""UPDATE memory_ops_incidents SET proposal_json='{{}}',
        todo_action='原资料已清零',updated_at=statement_timestamp()
        WHERE {WS} AND (target_memory_id=ANY(%(ids)s::uuid[]) OR
        (%(kind)s='run_batch' AND source_run_id=%(target)s))""",
        params,
    )
    clean = db.execute(
        f"""SELECT count(*) n FROM memory_items WHERE {WS}
        AND id=ANY(%(ids)s::uuid[]) AND status='deleted' AND content='[PURGED]'
        AND evidence_snippet IS NULL AND entity_tags='[]' AND embedding IS NULL
        AND superseded_by IS NULL AND source_run_id IS NULL AND source_session_id IS NULL
        AND consolidation_run_id IS NULL AND idempotency_key IS NULL""",
        params,
    ).fetchone()
    if clean["n"] != len(ids):
        raise HTTPException(503, "residue_detected")
    code = "REC-" + datetime.now(UTC).strftime("%Y%m%d-") + uuid4().hex[:12]
    # 删除原因也可能含原文，回执只存类别与摘要，不把正文搬进不可变记录。
    from .pipeline import content_hash

    receipt = db.execute(
        """INSERT INTO memory_deletion_receipts
        (receipt_code,tenant_id,workspace_id,actor_user_id,idempotency_key,target_scope,target_id,
         scrubbed_memory_ids,revoked_hash_count,invalidated_summary_ids,
         zero_residue_verified,probe_detail_json)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,true,%s) RETURNING *""",
        (
            code,
            s["tenant"],
            s["workspace"],
            s["user"],
            key,
            kind,
            str(target),
            params["ids"],
            len({r["content_hash"] for r in cleared}),
            [r["result_memory_id"] for r in result],
            Jsonb({"residue": 0, "checked": clean["n"], "reason_digest": content_hash(reason)}),
        ),
    ).fetchone()
    emit(
        db,
        s,
        "evolve",
        "purge",
        memory_id=None if batch else UUID(str(target)),
        run_id=str(target) if batch else None,
        payload_json={"scrubbed": len(cleared), "residue": 0},
    )
    return receipt
