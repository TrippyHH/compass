"""只在 Memory 专库执行查询，访问范围来自受认证的请求头。"""

import os
import re
from datetime import timedelta
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .contracts import MID_TERM, Item, Preload, Results, Saved, Search, Write

COLUMNS = """id, memory_type, memory_tier, scope_level, content, entity_tags,
source_run_id, valid_from, valid_to, status"""
# 每一种召回路径（包括最近兜底）都从同一授权集合出发。时间窗取左闭右开。
VISIBLE = """tenant_id=%(tenant)s AND workspace_id=%(workspace)s
 AND (scope_level='workspace' OR user_id=%(user)s)
 AND status='active' AND valid_from<=now() AND (valid_to IS NULL OR now()<valid_to)"""


def connect():
    dsn = os.getenv("MEMORY_DATABASE_URL")
    if not dsn:
        raise psycopg.OperationalError("memory database not configured")
    return psycopg.Connection[dict].connect(
        dsn, connect_timeout=2, options="-c statement_timeout=1200", row_factory=dict_row
    )


def ready() -> bool:
    with connect() as db:
        result = db.execute("""
          SELECT current_user='compass_memory_runtime'
          AND EXISTS(SELECT 1 FROM pg_extension WHERE extname='vector')
          AND to_regclass('public.memory_items') IS NOT NULL
          AND (SELECT array_agg(version_num::text) FROM public.alembic_version)
            = ARRAY['0001_memory_foundation'] AS ready
        """).fetchone()
        return bool(result and result["ready"])


def save(scope: dict[str, str], body: Write) -> Saved:
    mid = body.memory_type in MID_TERM
    defaulted = mid and not body.valid_days
    days = 60 if defaulted else body.valid_days
    with connect() as db:
        row = db.execute(
            f"""
          INSERT INTO public.memory_items (tenant_id,workspace_id,user_id,scope_level,
              memory_tier,memory_type,content,entity_tags,source_run_id,valid_to)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,now()+%s::interval) RETURNING {COLUMNS}
        """,
            (
                scope["tenant"],
                scope["workspace"],
                scope["user"],
                body.scope_level,
                "mid_term" if mid else "long_term",
                body.memory_type,
                body.content,
                Jsonb(body.entity_tags),
                body.source_run_id,
                timedelta(days=days) if days else None,
            ),
        ).fetchone()
        if not row:
            raise psycopg.DatabaseError("missing receipt")
        return Saved(**row, default_ttl_applied=defaulted)


def preload(scope: dict[str, str]) -> Preload:
    # 同一快照按层取最新八条，避免偏好挤掉短期内生效的例外。
    with connect() as db:
        rows = db.execute(
            f"""
          SELECT {COLUMNS} FROM (
            SELECT *,row_number() OVER (
              PARTITION BY memory_tier ORDER BY created_at DESC,id) AS position
            FROM public.memory_items WHERE {VISIBLE}
            AND (memory_type='user_preference' OR memory_tier='mid_term')
          ) AS ranked WHERE position<=8 ORDER BY position
        """,
            scope,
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


def search(scope: dict[str, str], body: Search) -> Results:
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
          ) SELECT {COLUMNS} FROM candidates
            WHERE rank=(SELECT min(rank) FROM candidates) AND (NOT %(strict)s OR rank=0)
            ORDER BY created_at DESC,id LIMIT %(count)s
        """,
            args,
        ).fetchall()
    return Results(items=[Item(**r) for r in rows])


def forget(scope: dict[str, str], item_id: UUID) -> bool:
    with connect() as db:
        row = db.execute(
            f"""
          UPDATE public.memory_items SET status='deleted', updated_at=now()
          WHERE {VISIBLE} AND id=%(id)s AND user_id=%(user)s RETURNING id
        """,
            {**scope, "id": item_id},
        ).fetchone()
        return row is not None
