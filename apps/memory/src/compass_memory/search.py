"""混合召回与证据回读。数据库先限定可见范围，三路候选共用一个只读快照。"""

from datetime import datetime

from fastapi import HTTPException

from .contracts import MID_TERM, Item, Matches, Recall, Search

SCOPE = """tenant_id=%(tenant)s AND workspace_id=%(workspace)s
    AND (scope_level='workspace' OR user_id=%(user)s)"""
CURRENT = """status='active' AND valid_from<=%(at)s AND (valid_to IS NULL OR valid_to>%(at)s)"""
HISTORY = """status IN ('active','expired','superseded') AND created_at<=%(at)s
    AND valid_from<=%(at)s AND (valid_to IS NULL OR valid_to>%(at)s)
    AND (invalidated_at IS NULL OR invalidated_at>%(at)s)"""
FIELDS = ", ".join(Item.model_fields)


def visible(history):
    return SCOPE + " AND " + (HISTORY if history else CURRENT)


def item(row):
    return Item(**{key: row[key] for key in Item.model_fields})


def read_clock(db):
    return db.execute("SELECT statement_timestamp() AS instant").fetchone()["instant"]


def detail(db, scope, item_id, as_of):
    # 前驱可以是已替代版本，但必须与根记录同属一个主体。只返回通过校验的边。
    at = as_of or read_clock(db)
    params = {**scope, "id": item_id, "at": at, "history": as_of is not None}
    rows = db.execute(
        f"""
        WITH root AS (SELECT {FIELDS},user_id,superseded_by FROM public.memory_items
            WHERE id=%(id)s AND {visible(as_of is not None)})
        SELECT {FIELDS},'item' AS edge FROM root
        UNION ALL
        SELECT {", ".join("n." + k for k in Item.model_fields)},
            CASE WHEN n.superseded_by=r.id THEN 'previous' ELSE 'following' END
        FROM root r JOIN public.memory_items n
          ON ((n.superseded_by=r.id AND n.status='superseded')
              OR (r.superseded_by=n.id AND r.status='superseded'))
          AND n.scope_level=r.scope_level AND n.user_id=r.user_id AND n.id<>r.id
        WHERE n.tenant_id=%(tenant)s AND n.workspace_id=%(workspace)s
          AND n.status<>'deleted' AND (NOT %(history)s OR n.created_at<=%(at)s)
    """,
        params,
    ).fetchall()
    if not rows:
        raise HTTPException(404, "memory_item_unavailable")
    return Recall(**{row["edge"]: item(row) for row in rows})


def rank(row, ranks, at: datetime):
    # 每条记录每一路仅计一次，距离和文本分数不直接相加。
    rrf = sum(1 / (60 + position) for position in ranks.values())
    kind = row["memory_type"]
    age = max(0, (at - row["created_at"]).total_seconds() / 86400)
    if kind in MID_TERM:
        decay = 1.0
    elif kind in {"user_preference", "entity_alias"}:
        decay = max(0.85, 2 ** (-age / 365))
    else:
        decay = max(0.65, 2 ** (-age / 180))
    authority = (
        1.2 if row["source_type"] in {"explicit", "manual_ui"} else max(0.85, row["confidence"])
    )
    scope = 1.05 if row["scope_level"] == "user" else 1.0
    return {
        "id": str(row["id"]),
        "ranks": ranks,
        "rrf_score": rrf,
        "decay": decay,
        "authority": authority,
        "scope_weight": scope,
        "final_score": rrf * decay * authority * scope,
    }


def hybrid(db, scope, body: Search, words: list[str]):
    db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    db.execute("SET LOCAL statement_timeout = '1400ms'")
    meta = db.execute("SELECT extversion FROM pg_extension WHERE extname='vector'").fetchone()
    at = body.as_of or read_clock(db)
    types = body.memory_types or ([body.memory_type] if body.memory_type else [])
    params = {
        **scope,
        "at": at,
        "query": body.query.lower(),
        "words": words,
        "types": types,
        "vector": str(body.embedding) if body.embedding else None,
    }
    where = visible(body.as_of is not None)
    if types:
        where += " AND memory_type=ANY(%(types)s::text[])"
    if body.created_by_me:
        where += " AND user_id=%(user)s"
    # 不取其他主体的行数。过滤统计只覆盖调用者有权看到的范围。
    counts = {}
    if body.include_trace:
        counts = db.execute(
            f"""SELECT count(*) AS scoped,
            count(*) FILTER (WHERE {where}) AS eligible FROM public.memory_items
            WHERE {SCOPE} AND status<>'deleted'""",
            params,
        ).fetchone()
    lanes = {}
    lanes["lexical"] = db.execute(
        f"""
        SELECT * FROM (
          SELECT {FIELDS},created_at, strpos(lower(content),%(query)s)>0 AS exact,
            (SELECT count(*) FROM unnest(%(words)s::text[]) w
               WHERE strpos(lower(content),w)>0) AS hits
          FROM public.memory_items WHERE {where}
        ) matched WHERE exact OR hits>0
        ORDER BY exact DESC,hits DESC,created_at DESC,id DESC LIMIT 30
    """,
        params,
    ).fetchall()
    lanes["tag"] = db.execute(
        f"""
        SELECT {FIELDS},created_at FROM public.memory_items
        WHERE {where} AND entity_tags ?| %(words)s::text[]
        ORDER BY (SELECT count(*) FROM unnest(%(words)s::text[]) w
           WHERE entity_tags ? w) DESC, created_at DESC,id DESC LIMIT 30
    """,
        params,
    ).fetchall()
    if body.embedding:
        # 旧 pgvector 没有 iterative_scan。历史查询的谓词不能套用 active 部分索引。
        version = tuple(map(int, meta["extversion"].split(".")[:2]))
        if version >= (0, 8):
            db.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
        else:
            db.execute("SET LOCAL hnsw.ef_search = 100")
        lanes["vector"] = db.execute(
            f"""
            WITH nearest AS MATERIALIZED (
              SELECT {FIELDS},created_at,embedding <=> %(vector)s::public.vector AS distance
              FROM public.memory_items WHERE {where} AND embedding IS NOT NULL
              ORDER BY embedding <=> %(vector)s::public.vector LIMIT 30
            ) SELECT * FROM nearest WHERE distance<=0.75
            ORDER BY distance,created_at DESC,id DESC
        """,
            params,
        ).fetchall()
    rows = {}
    ranks = {}
    for channel, lane in lanes.items():
        for pos, row in enumerate(lane, 1):
            key = str(row["id"])
            rows[key] = row
            ranks.setdefault(key, {})[channel] = pos
    ordered = [rank(row, ranks[key], at) for key, row in rows.items()]
    ordered.sort(
        key=lambda x: (x["final_score"], rows[x["id"]]["created_at"], x["id"]), reverse=True
    )
    items = [item(rows[x["id"]]) for x in ordered[: body.limit]]
    reason = "" if body.embedding else "embedding_unavailable"
    trace = (
        {
            "filters": counts,
            # 精确命中属于词法候选的子集，仅拆分观测计数，不重复参与融合排名。
            "channels": {
                **{k: len(v) for k, v in lanes.items()},
                "exact": sum(bool(row["exact"]) for row in lanes["lexical"]),
            },
            "candidates": ordered,
            "selected": [str(i.id) for i in items],
            "as_of": at.isoformat(),
            "degraded_reason": reason,
        }
        if body.include_trace
        else None
    )
    return Matches(
        items=items,
        match_stage="hybrid" if body.embedding else "lexical",
        degraded_reason=reason,
        trace=trace,
    )
