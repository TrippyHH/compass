"""同一套工作区维护函数供定时任务和人工操作使用。"""

import asyncio
import json
import logging
import os
import re
import unicodedata
from collections import defaultdict
from math import sumprod
from uuid import uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from . import repository as repo
from .governance import WS, emit, lock
from .pipeline import normalize_tags


def similar(a, b):
    # 相近向量也可能是相反的规则，先保护数字、单位、极性和业务方向。
    def tokens(row):
        text = unicodedata.normalize("NFKC", row["content"]).casefold()
        guard = re.findall(
            r"\d+(?:\.\d+)?|万元|亿元|元|不|无|未|取消|禁止|仅|升|降|增加|减少|[<>%]", text
        )
        plain = re.sub(r"[\W_]+", "", text)
        return guard, {plain[i : i + 2] for i in range(len(plain) - 1)}

    x, left = tokens(a)
    y, right = tokens(b)
    if x != y:
        return False
    if a["embedding"] and b["embedding"]:
        u, v = json.loads(a["embedding"]), json.loads(b["embedding"])
        return sumprod(u, v) >= 0.92 * (sumprod(u, u) * sumprod(v, v)) ** 0.5
    return len(left & right) >= 0.85 * max(1, len(left | right))


def consolidate(db, s):
    groups = defaultdict(list)
    rows = db.execute(
        f"""SELECT id,user_id,scope_level,memory_type,version,
        content,entity_tags,embedding::text FROM memory_items WHERE {WS} AND {repo.ACTIVE}
        AND memory_tier='long_term' AND valid_to IS NULL AND conflict_state='none'
        AND source_type IN ('implicit_run','implicit_goal') AND consolidation_run_id IS NULL
        ORDER BY confidence DESC,(evidence_snippet IS NOT NULL) DESC,updated_at DESC,id
        LIMIT 500 FOR UPDATE""",
        s,
    ).fetchall()
    for row in rows:
        groups[row["scope_level"], row["user_id"], row["memory_type"]].append(row)
    made = []
    for (level, _, kind), bucket in groups.items():
        while len(bucket) >= 2:
            # 所有成员须两两相似，防止 A 像 B、B 像 C 就吞并完全不同的 A 和 C。
            cluster = [bucket.pop(0)]
            for r in bucket.copy():
                if all(similar(r, m) for m in cluster):
                    cluster.append(r)
                    bucket.remove(r)
                    if len(cluster) == 5:
                        break
            if len(cluster) < 2:
                continue
            rid, bid = uuid4(), uuid4()
            ids = [r["id"] for r in cluster]
            tags = normalize_tags([tag for r in cluster for tag in r["entity_tags"]])
            snapshot = [dict(id=str(r["id"]), version=r["version"]) for r in cluster]
            params = {
                **s,
                "rid": rid,
                "bid": bid,
                "source": ids[0],
                "ids": ids,
                "tags": Jsonb(tags),
            }
            db.execute(
                f"""INSERT INTO memory_items (id,tenant_id,workspace_id,user_id,scope_level,
                memory_type,memory_tier,content,entity_tags,source_type,confidence,evidence_snippet,
                content_hash,version,embedding,source_run_id,source_session_id,consolidation_run_id)
                SELECT %(rid)s,tenant_id,workspace_id,user_id,scope_level,memory_type,memory_tier,
                  content,%(tags)s,source_type,confidence,evidence_snippet,content_hash,version+1,
                  embedding,source_run_id,source_session_id,%(bid)s FROM memory_items
                WHERE {WS} AND id=%(source)s""",
                params,
            )
            db.execute(
                """INSERT INTO memory_consolidation_runs(id,tenant_id,workspace_id,
                scope_level,memory_type,result_memory_id,source_memory_ids,source_snapshot_json,
                triggered_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    bid,
                    s["tenant"],
                    s["workspace"],
                    level,
                    kind,
                    rid,
                    ids,
                    Jsonb(snapshot),
                    s["user"],
                ),
            )
            db.execute(
                f"""UPDATE memory_items SET status='superseded',
                invalidated_at=statement_timestamp(),updated_at=statement_timestamp()
                WHERE {WS} AND id=ANY(%(ids)s)""",
                params,
            )
            emit(db, s, "evolve", "consolidate", memory_id=rid, payload_json={"sources": len(ids)})
            made.append(bid)
            if len(made) == 20:
                return made
    return made


def rollback(db, s, bid):
    lock(db, s)
    params = {**s, "bid": bid}
    run = db.execute(
        f"""SELECT * FROM memory_consolidation_runs WHERE {WS}
        AND id=%(bid)s FOR UPDATE""",
        params,
    ).fetchone()
    if not run:
        raise HTTPException(404, "batch_not_found")
    params.update(rid=run["result_memory_id"], ids=run["source_memory_ids"])
    item = db.execute(
        f"""SELECT status,superseded_by,content FROM memory_items
        WHERE {WS} AND id=%(rid)s FOR UPDATE""",
        params,
    ).fetchone()
    if run["status"] != "applied" or item["status"] != "active" or item["superseded_by"]:
        successor = db.execute(
            f"""SELECT content FROM memory_items
          WHERE {WS} AND status<>'deleted' AND id=%(id)s""",
            {**s, "id": item["superseded_by"]},
        ).fetchone()
        raise HTTPException(
            409,
            {
                "code": "rollback_blocked",
                "blocking_successor": successor,
                "before": item["content"] if item["status"] != "deleted" else None,
            },
        )
    changed = db.execute(
        f"""UPDATE memory_items SET status='active',invalidated_at=NULL,
        updated_at=statement_timestamp() WHERE {WS} AND id=ANY(%(ids)s)
        AND status='superseded' AND superseded_by IS NULL RETURNING id,version""",
        params,
    ).fetchall()
    if {str(r["id"]): r["version"] for r in changed} != {
        r["id"]: r["version"] for r in run["source_snapshot_json"]
    }:
        raise HTTPException(409, "source_changed")
    db.execute(
        f"""UPDATE memory_items SET status='superseded',invalidated_at=statement_timestamp(),
        updated_at=statement_timestamp() WHERE {WS} AND id=%(rid)s""",
        params,
    )
    db.execute(
        f"""UPDATE memory_consolidation_runs SET status='rolled_back',
        rolled_back_at=statement_timestamp() WHERE {WS} AND id=%(bid)s""",
        params,
    )
    emit(
        db, s, "evolve", "rollback", memory_id=params["rid"], payload_json={"sources": len(changed)}
    )
    return {"restored_ids": params["ids"], "rolled_back_id": params["rid"]}


def maintain(db, s, tasks):
    if not lock(db, s, wait=False):
        return {"skipped": "busy"}
    result = {}
    if "expire" in tasks:
        rows = db.execute(
            f"""UPDATE memory_items SET status='expired',updated_at=statement_timestamp()
            WHERE {WS} AND status='active' AND valid_to<=statement_timestamp()
            RETURNING id""",
            s,
        ).fetchall()
        result["expired"] = len(rows)
        if rows:
            emit(db, s, "evolve", "expire", payload_json={"count": len(rows)})
    if "sync_hits" in tasks:
        # 不在召回路径更新热点行。按去重后的事件重新聚合，重复执行不增加计数。
        result["hits"] = db.execute(
            f"""WITH observations AS (
            SELECT e.id,e.created_at,h.value FROM memory_audit_events e
            CROSS JOIN LATERAL jsonb_array_elements_text(e.payload_json->'hit_ids') h
            WHERE {WS} AND stage IN ('search','preload') AND outcome IN ('ok','degraded')
          ), counts AS (
            SELECT value,count(DISTINCT id) AS n,max(created_at) AS latest
            FROM observations GROUP BY value)
          UPDATE memory_items SET hit_count=n,last_hit_at=latest FROM counts
          WHERE {WS} AND id::text=value AND status<>'deleted'
            AND (hit_count,last_hit_at) IS DISTINCT FROM (n,latest)""",
            s,
        ).rowcount
    if "consolidate" in tasks:
        result["consolidations"] = consolidate(db, s)
    if "diagnose" in tasks:
        from .incidents import diagnose

        result["signals"] = diagnose(db, s)
    return result


def sweep():
    with repo.connect() as db:
        groups = db.execute("""SELECT tenant_id tenant,workspace_id workspace FROM memory_items
            UNION SELECT tenant_id,workspace_id FROM memory_audit_events
            WHERE created_at>now()-interval '7 days'""").fetchall()
    for group in groups:
        try:
            with repo.connect() as db:
                s = {**group, "user": "system"}
                if not lock(db, s, wait=False):
                    continue
                period = max(1, int(os.getenv("COMPASS_MEMORY_CONSOLIDATION_INTERVAL_HOURS", "24")))
                recent = db.execute(
                    f"""SELECT 1 FROM memory_audit_events WHERE {WS}
                    AND event_type='sweep' AND created_at>=now()-%(h)s*interval '1 hour'
                    LIMIT 1""",
                    {**s, "h": period},
                ).fetchone()
                tasks = ["expire", "sync_hits", "diagnose"]
                if not recent:
                    tasks.append("consolidate")
                    emit(db, s, "evolve", "sweep")
                maintain(db, s, tasks)
        except Exception:
            logging.getLogger(__name__).warning("记忆维护失败，当前工作区已回滚")


async def loop():
    while True:
        try:
            await asyncio.to_thread(sweep)
        except Exception:
            logging.getLogger(__name__).warning("维护扫描失败，等待下轮重试")
        await asyncio.sleep(
            max(1, int(os.getenv("COMPASS_MEMORY_MAINTENANCE_INTERVAL_SECONDS", "900")))
        )
