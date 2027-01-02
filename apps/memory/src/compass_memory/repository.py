"""只在 Memory 专库执行查询，访问范围来自受认证的请求头。"""

import os
import re
from datetime import UTC, datetime
from uuid import UUID

import psycopg
from fastapi import HTTPException
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import governance as gov
from .contracts import MID_TERM, Edit, Filters, Item, Preload, Results, Saved, Search, Write
from .pipeline import conflict_candidates, content_hash, decide_conflict, normalize_tags, window
from .schema import OPS_READY, VECTOR_READY

COLUMNS = """id, memory_type, memory_tier, scope_level, content, entity_tags,
source_run_id, source_session_id, valid_from, valid_to, status,version,source_type,confidence,
evidence_snippet,updated_at"""
OWNER = """tenant_id=%(tenant)s AND workspace_id=%(workspace)s AND
    user_id=%(user)s AND scope_level='user'"""
SETTINGS = """tenant_id=%(tenant)s AND workspace_id=%(workspace)s AND user_id=%(user)s"""
# 每种召回都用左闭右开的有效窗。排队等锁的事务可能早于前一版生效。
# 使用取得锁之后的语句时钟，避免 transaction_timestamp() 让刚提交的新版本“不可见”。
ACTIVE = """status='active' AND valid_from<=statement_timestamp()
    AND (valid_to IS NULL OR statement_timestamp()<valid_to)"""
VISIBLE = OWNER + " AND " + ACTIVE


def connect():
    dsn = os.getenv("MEMORY_DATABASE_URL")
    if not dsn:
        raise psycopg.OperationalError("memory database not configured")
    return psycopg.Connection[dict].connect(
        dsn, connect_timeout=2, options="-c statement_timeout=1200", row_factory=dict_row
    )


def ready() -> bool:
    with connect() as db:
        result = db.execute(f"""
          SELECT current_user='compass_memory_runtime'
          AND EXISTS(SELECT 1 FROM pg_extension WHERE extname='vector')
          AND to_regclass('public.memory_items') IS NOT NULL
          AND to_regclass('public.memory_user_settings') IS NOT NULL
          AND (SELECT array_agg(version_num::text) FROM public.alembic_version)
            = ARRAY['0004_memoryops_governance']
          AND {VECTOR_READY} AND {OPS_READY} AS ready
        """).fetchone()
        return bool(result and result["ready"])


def lock_owner(db, scope):
    gov.lock(db, scope)
    # 所有入口统一按主体串行化。否则两个同时到达的请求都可能看不到彼此的新版本。
    db.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
        (str((scope["tenant"], scope["workspace"], scope["user"])),),
    )


def settings(scope, enabled=None):
    with connect() as db:
        if enabled is not None:
            lock_owner(db, scope)
            db.execute(
                """
            INSERT INTO public.memory_user_settings(tenant_id,
                workspace_id,user_id,auto_extract_enabled)
            VALUES(%(tenant)s,%(workspace)s,%(user)s,%(enabled)s)
            ON CONFLICT(tenant_id,workspace_id,user_id) DO UPDATE SET
            auto_extract_enabled=excluded.auto_extract_enabled,updated_at=statement_timestamp()
            """,
                {**scope, "enabled": enabled},
            )
        return read_settings(db, scope)


def read_settings(db, scope):
    return db.execute(
        f"""SELECT auto_extract_enabled,updated_at FROM
            public.memory_user_settings WHERE {SETTINGS}""",
        scope,
    ).fetchone() or {"auto_extract_enabled": True, "updated_at": None}


def receipt(row, operation, defaulted=False, previous=None, reason=None):
    return Saved(
        **{k: row[k] for k in Item.model_fields},
        operation=operation,
        superseded_id=previous,
        default_ttl_applied=defaulted,
        rejected_reason=reason,
    )


def save(scope: dict[str, str], body: Write, *, shared=False) -> Saved:
    if shared and (body.memory_type == "user_preference" or body.source_type != "manual_ui"):
        raise HTTPException(422, "invalid_workspace_memory")
    owner = (gov.WS + " AND scope_level='workspace'") if shared else OWNER
    digest = content_hash(body.content)
    key = body.idempotency_key
    if not key and body.source_run_id:
        key = content_hash(
            str(
                (
                    scope["tenant"],
                    scope["workspace"],
                    scope["user"],
                    body.source_run_id,
                    body.memory_type,
                    digest,
                )
            )
        )
    implicit = body.source_type.startswith("implicit")
    args = {**scope, "key": key, "digest": digest, "kind": body.memory_type}
    with connect() as db:
        lock_owner(db, scope)
        if key:
            # 键在租户内唯一。不同用户碰巧使用同一键时不返回对方历史数据。
            db.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,1))",
                (scope["tenant"] + ":" + key,),
            )
            existing = db.execute(
                f"""SELECT {COLUMNS},({owner}) AS owned FROM public.memory_items
                WHERE tenant_id=%(tenant)s AND idempotency_key=%(key)s""",
                args,
            ).fetchone()
            if existing:
                if not existing["owned"]:
                    raise HTTPException(403, "forbidden")
                return receipt(existing, "NOOP", reason="idempotent_replay")
        if why_blocked := gov.blocked(db, scope, body):
            gov.emit(
                db,
                scope,
                "extract",
                "write_gate",
                run_id=body.source_run_id,
                outcome="rejected",
                reason_code=why_blocked,
            )
            if why_blocked == "poison_blocked" and body.source_run_id:
                from .incidents import signal

                signal(db, scope, "security", None, body.source_run_id)
            db.commit()
            raise HTTPException(422, why_blocked)
        if implicit:
            if not read_settings(db, scope)["auto_extract_enabled"]:
                raise HTTPException(409, "auto_extract_disabled")
            blocked = db.execute(
                f"""SELECT {COLUMNS} FROM public.memory_items WHERE {gov.WS}
                AND (scope_level='workspace' OR user_id=%(user)s)
                AND content_hash=%(digest)s AND status='deleted'
                AND invalidated_at>statement_timestamp()-interval '90 days'
                ORDER BY invalidated_at DESC LIMIT 1""",
                args,
            ).fetchone()
            if blocked:
                gov.emit(
                    db,
                    scope,
                    "extract",
                    "write_gate",
                    run_id=body.source_run_id,
                    outcome="rejected",
                    reason_code="revoked_by_user",
                )
                return receipt(blocked, "NOOP", reason="revoked_by_user")
        # 同文去重优先。非精确命中时按标签与主题匹配决定版本归属。
        with db.cursor(name="memory_candidates") as cursor:
            cursor.itersize = 64
            cursor.execute(
                f"""SELECT {COLUMNS},content_hash FROM public.memory_items
                WHERE {owner} AND {ACTIVE} AND memory_type=%(kind)s
                  AND (%(kind)s<>'decision_trace' OR content_hash=%(digest)s)
                ORDER BY updated_at DESC,id""",
                args,
            )
            rows = conflict_candidates(body, cursor, digest)
        operation, previous, why = decide_conflict(body, rows, digest)
        if operation == "NOOP":
            assert previous is not None
            gov.emit(
                db,
                scope,
                "extract",
                "write_gate",
                run_id=body.source_run_id,
                memory_id=previous["id"],
                outcome="rejected" if why == "authority_protected" else "skipped",
                reason_code=why,
            )
            return receipt(previous, operation, reason=why)
        if implicit and (
            body.confidence < 0.85
            or body.memory_type not in {"entity_alias", "user_preference", "decision_trace"}
        ):
            raise HTTPException(422, "invalid_extraction")
        try:
            clock = db.execute("SELECT statement_timestamp() AS instant").fetchone()
            assert clock
            start, end, defaulted = window(body, clock["instant"])
        except (ValueError, OverflowError):
            raise HTTPException(422, "invalid_window") from None
        args.update(
            level="workspace" if shared else "user",
            embedding=str(body.embedding) if body.embedding else None,
            content=body.content,
            tier="mid_term" if body.memory_type in MID_TERM else "long_term",
            start=start,
            end=end,
            tags=Jsonb(normalize_tags(body.entity_tags)),
            run=body.source_run_id,
            session=body.source_session_id,
            source=body.source_type,
            confidence=body.confidence if implicit else 1.0,
            evidence=body.evidence_snippet,
            version=previous["version"] + 1 if previous else 1,
        )
        row = db.execute(
            f"""
            INSERT INTO public.memory_items (tenant_id,workspace_id,user_id,scope_level,
              memory_type,memory_tier,content,entity_tags,source_run_id,source_session_id,valid_from,valid_to,
              source_type,confidence,evidence_snippet,idempotency_key,content_hash,version,embedding)
            VALUES (%(tenant)s,%(workspace)s,%(user)s,%(level)s,%(kind)s,%(tier)s,
              %(content)s,%(tags)s,
              %(run)s,%(session)s,%(start)s,%(end)s,%(source)s,%(confidence)s,
                  %(evidence)s,%(key)s,%(digest)s,%(version)s,%(embedding)s::public.vector)
            RETURNING {COLUMNS}""",
            args,
        ).fetchone()
        assert row
        if previous:
            db.execute(
                f"""UPDATE public.memory_items SET status='superseded',superseded_by=%(new)s,
                updated_at=statement_timestamp(),invalidated_at=statement_timestamp()
              WHERE {owner} AND id=%(old)s""",
                {**scope, "new": row["id"], "old": previous["id"]},
            )
            gov.invalidate(db, scope, previous["id"])
            if not implicit:
                correction(db, scope, previous, row)
            else:
                gov.emit(
                    db,
                    scope,
                    "store",
                    "auto_correction",
                    memory_id=previous["id"],
                    run_id=body.source_run_id,
                    payload_json={"successor_id": str(row["id"])},
                )
        gov.emit(
            db,
            scope,
            "store",
            "save",
            memory_id=row["id"],
            run_id=body.source_run_id,
            payload_json={"operation": operation, "tier": row["memory_tier"]},
        )
        return receipt(row, operation, defaulted, previous["id"] if previous else None)


def preload(scope: dict[str, str], shared: bool = False) -> Preload:
    from .search import CURRENT, SCOPE, read_clock

    where = (SCOPE if shared else OWNER) + " AND " + CURRENT
    # 同一快照按层取最新八条，避免偏好挤掉短期内生效的例外。
    with connect() as db:
        rows = db.execute(
            f"""
          SELECT {COLUMNS} FROM (
            SELECT *,row_number() OVER (
              PARTITION BY memory_tier ORDER BY created_at DESC,id) AS position
            FROM public.memory_items WHERE {where}
            AND (memory_type='user_preference' OR memory_tier='mid_term')
          ) AS ranked WHERE position<=8 ORDER BY position
        """,
            {**scope, "at": read_clock(db)},
        ).fetchall()
    return Preload(
        user_preferences=[Item(**r) for r in rows if r["memory_type"] == "user_preference"],
        active_business_context=[Item(**r) for r in rows if r["memory_tier"] == "mid_term"],
    )


def keywords(query: str) -> list[str]:
    # 中文没有显式词界，补充相邻双字供换词查询。SQL 用 strpos 按字面处理 % 和 _。
    parts = re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]+", query.lower())
    pairs = [
        word[i : i + 2]
        for word in parts
        if "\u3400" <= word[0] <= "\u9fff"
        for i in range(len(word) - 1)
    ]
    return list(dict.fromkeys(parts + pairs))[:64]


def search(scope: dict[str, str], body: Search):
    if body.mode == "hybrid":
        from .search import hybrid

        with connect() as db:
            return hybrid(db, scope, body, keywords(body.query))
    args = {
        **scope,
        "kind": body.memory_type,
        "query": body.query.lower(),
        "words": keywords(body.query),
        "count": body.limit,
        "strict": body.for_forget,
    }
    # 先按原文子串，再按标签与关键词，最后仅在同一可见范围取近期项。
    # 遗忘必须是本人创建的精确匹配，禁止将兜底候选当作删除依据。
    with connect() as db:
        rows = db.execute(
            f"""
          WITH candidates AS (
            SELECT {COLUMNS},created_at,CASE
              WHEN strpos(lower(content),%(query)s)>0 THEN 0
              WHEN EXISTS (SELECT FROM jsonb_array_elements_text(entity_tags) tag
                           WHERE strpos(lower(tag),%(query)s)>0
                              OR strpos(%(query)s,lower(tag))>0) THEN 1
              WHEN EXISTS (SELECT FROM unnest(%(words)s::text[]) w
                           WHERE strpos(lower(content),w)>0 OR EXISTS (
                             SELECT FROM jsonb_array_elements_text(entity_tags) tag
                             WHERE strpos(lower(tag),w)>0)) THEN 2
              ELSE 3 END AS rank
            FROM public.memory_items WHERE {VISIBLE}
            AND (%(kind)s='' OR memory_type=%(kind)s)
            AND (NOT %(strict)s OR user_id=%(user)s)
          ) SELECT {COLUMNS},rank FROM candidates
            WHERE rank=(SELECT min(rank) FROM candidates) AND (NOT %(strict)s OR rank=0)
            ORDER BY created_at DESC,id LIMIT %(count)s
        """,
            args,
        ).fetchall()
    from .contracts import Matches

    return Matches(
        items=[Item(**{k: r[k] for k in Item.model_fields}) for r in rows],
        match_stage=(
            "none" if not rows else ("exact", "keywords", "keywords", "recent")[rows[0]["rank"]]
        ),
    )


def list_items(scope, filters: Filters):
    params = {**scope, **filters.model_dump()}
    group = (
        "status='expired' OR (status='active' AND valid_to<=statement_timestamp())"
        if filters.status_group == "expired"
        else ACTIVE
    )
    with connect() as db:
        rows = db.execute(
            f"""
            SELECT {COLUMNS} FROM public.memory_items WHERE {OWNER} AND ({group})
            AND (%(memory_type)s='' OR memory_type=%(memory_type)s)
            AND (%(source_type)s='' OR source_type=%(source_type)s OR
                 (%(source_type)s='implicit' AND source_type IN ('implicit_run','implicit_goal')))
            AND (%(tag)s='' OR entity_tags ? %(tag)s)
            AND (%(q)s='' OR strpos(lower(content),lower(%(q)s))>0)
            AND (%(source_run_id)s='' OR source_run_id=%(source_run_id)s)
            ORDER BY updated_at DESC,id LIMIT %(limit)s""",
            params,
        ).fetchall()
        if filters.status_group == "expired":
            for row in rows:
                row["status"] = "expired"
        return Results(items=[Item(**r) for r in rows])


def owned(db, scope, item_id, *, admin=False):
    owner = gov.WS if admin else OWNER
    lock_owner(db, scope)
    row = db.execute(
        f"""SELECT {COLUMNS},user_id FROM public.memory_items WHERE {owner}
        AND id=%(id)s FOR UPDATE""",
        {**scope, "id": item_id},
    ).fetchone()
    if not row:
        raise HTTPException(404 if admin else 403, "forbidden")
    if row["status"] == "superseded":
        # 允许显式纠正仍在生效整合批次内的原件，普通旧版本仍然只读。
        if not db.execute(
            f"""SELECT 1 FROM memory_consolidation_runs WHERE {gov.WS}
             AND status='applied' AND %(id)s=ANY(source_memory_ids)""",
            {**scope, "id": item_id},
        ).fetchone():
            raise HTTPException(409, "successor_exists")
    if row["status"] == "deleted":
        raise HTTPException(404, "memory_not_found")
    return row


def correction(db, s, old, row):
    gov.emit(
        db,
        s,
        "store",
        "explicit_correction",
        memory_id=old["id"],
        run_id=old["source_run_id"],
        payload_json={"successor_id": str(row["id"]), "tier": row["memory_tier"]},
    )


def update_item(scope, item_id, body: Edit, *, admin=False):
    with connect() as db:
        try:
            return revise(db, scope, item_id, body, admin=admin)
        except HTTPException as error:
            if error.detail == "poison_blocked":
                # 拒写在任何变更之前返回，单独保留拦截证据。
                gov.emit(
                    db,
                    scope,
                    "extract",
                    "write_gate",
                    memory_id=item_id,
                    outcome="rejected",
                    reason_code="poison_blocked",
                )
                db.commit()
            raise


def revise(db, scope, item_id, body: Edit, *, admin=False):
    old = owned(db, scope, item_id, admin=admin)
    owner = gov.WS if admin else OWNER
    now = datetime.now(UTC)
    expired = old["status"] == "expired" or (old["valid_to"] and old["valid_to"] <= now)
    end = body.valid_to if "valid_to" in body.model_fields_set else old["valid_to"]
    if body.reactivate:
        if not expired or old["memory_type"] not in MID_TERM or not end or end <= now:
            raise HTTPException(422, "invalid_renewal")
    elif expired:
        raise HTTPException(409, "renew_first")
    if (end and (end <= now or end <= old["valid_from"])) or (
        (body.memory_type or old["memory_type"]) in MID_TERM and not end
    ):
        raise HTTPException(422, "invalid_window")
    if not body.model_fields_set.intersection(
        {"content", "valid_to", "memory_type", "entity_tags"}
    ):
        raise HTTPException(422, "empty_edit")
    content = body.content or old["content"]
    tags = normalize_tags(body.entity_tags) if body.entity_tags is not None else old["entity_tags"]
    if any("\x00" in tag for tag in tags):
        raise HTTPException(422, "invalid_tag")
    params = {
        **scope,
        "id": item_id,
        "content": content,
        "digest": content_hash(content),
        "tags": Jsonb(tags),
        "end": end,
    }
    # 任何编辑都追加版本，避免旧日期查询读到后来修正的正文。
    # 仅同文复制向量，改写后等待调用方重新提供，不沿用旧语义。
    kind = body.memory_type or old["memory_type"]
    if kind == "user_preference" and old["scope_level"] == "workspace":
        raise HTTPException(422, "invalid_workspace_memory")
    if gov.unsafe(" ".join([content, *tags])):
        raise HTTPException(422, "poison_blocked")
    params.update(kind=kind, tier="mid_term" if kind in MID_TERM else "long_term")
    row = db.execute(
        f"""
            INSERT INTO public.memory_items(tenant_id,workspace_id,user_id,scope_level,
                memory_type,memory_tier,content,content_hash,entity_tags,valid_from,valid_to,
                source_type,version,source_run_id,source_session_id,embedding,created_at)
            SELECT tenant_id,workspace_id,user_id,scope_level,%(kind)s,%(tier)s,%(content)s,
                %(digest)s,%(tags)s,valid_from,%(end)s,'manual_ui',version+1,source_run_id,
                source_session_id,CASE WHEN content=%(content)s THEN embedding END,
                statement_timestamp()
            FROM public.memory_items WHERE {owner} AND id=%(id)s RETURNING {COLUMNS}
        """,
        params,
    ).fetchone()
    assert row
    db.execute(
        f"""UPDATE public.memory_items SET status='superseded',superseded_by=%(new)s,
              updated_at=statement_timestamp(),invalidated_at=statement_timestamp()
              WHERE {owner} AND id=%(id)s""",
        {**params, "new": row["id"]},
    )
    gov.invalidate(db, scope, item_id)
    correction(db, scope, old, row)
    return receipt(row, "UPDATE", previous=item_id)


def forget(scope: dict[str, str], item_id: UUID, *, undo=False):
    from uuid import uuid4

    with connect() as db:
        if not undo:
            receipt = gov.scrub(db, scope, item_id, uuid4().hex, "personal", personal=True)
            ids = receipt["scrubbed_memory_ids"]
            return {
                "deleted": True,
                "deleted_ids": ids,
                "deleted_count": len(ids),
                "restored_id": None,
                "receipt_code": receipt["receipt_code"],
            }
        current = owned(db, scope, item_id)
        if current["status"] != "active" or current["source_type"] not in {"explicit", "manual_ui"}:
            raise HTTPException(409, "not_undoable")
        args = {**scope, "id": item_id}
        db.execute(
            f"""UPDATE public.memory_items SET status='deleted',content='[PURGED]',
                embedding=NULL,evidence_snippet=NULL,source_session_id=NULL,
                entity_tags='[]',idempotency_key=NULL,
                invalidated_at=statement_timestamp(),updated_at=statement_timestamp()
            WHERE {OWNER} AND id=%(id)s""",
            args,
        )
        # 只恢复直接前驱。仍处于过去有效窗的旧条目不会重新进入预加载。
        prior = db.execute(
            f"""UPDATE public.memory_items SET status='active',superseded_by=NULL,
              invalidated_at=NULL,updated_at=statement_timestamp() WHERE {OWNER}
                  AND status='superseded' AND superseded_by=%(id)s RETURNING id""",
            args,
        ).fetchone()
        gov.emit(db, scope, "evolve", "undo", memory_id=item_id, run_id=current["source_run_id"])
        return {
            "deleted": True,
            "deleted_ids": [item_id],
            "deleted_count": 1,
            "restored_id": prior["id"] if prior else None,
        }
