"""指标只读取本工作区数据，缺少分母时返回空，避免把没有样本解释为零缺陷。"""

from collections import Counter

from fastapi import HTTPException

from .governance import STAGES, WS
from .repository import ACTIVE, COLUMNS

DORMANT = "coalesce(last_hit_at,created_at)<statement_timestamp()-interval '30 days'"
VISIBLE = "status<>'deleted'"
ASSET = (
    COLUMNS + ",user_id,created_at,hit_count,last_hit_at,conflict_state,consolidation_run_id,"
    "embedding IS NOT NULL embedded"
)


def percent(n, d):
    return round(100 * n / d, 3) if d else None


def items(db, s, filters):
    status = filters.status
    p = {**s, **filters.model_dump()}
    clause = f"""{WS} AND {VISIBLE} AND (%(tier)s='' OR memory_tier=%(tier)s)
        AND (%(memory_type)s='' OR memory_type=%(memory_type)s)
        AND (%(scope_level)s='' OR scope_level=%(scope_level)s)
        AND (%(source_type)s='' OR source_type=%(source_type)s)
        AND (%(q)s='' OR strpos(lower(content),lower(%(q)s))>0)"""
    states = {
        "active": ACTIVE,
        "conflict": f"{ACTIVE} AND conflict_state<>'none'",
        "superseded": "status='superseded'",
        "expired": "status='expired' OR (status='active' AND valid_to<=statement_timestamp())",
        "all": "true",
    }
    fields = ",".join(f'count(*) FILTER (WHERE {expr}) AS "{k}"' for k, expr in states.items())
    counts = db.execute(
        f"""SELECT {fields},count(*) FILTER(WHERE {ACTIVE} AND {DORMANT}) dormant
        FROM memory_items WHERE {clause}""",
        p,
    ).fetchone()
    order = {"recorded": "created_at", "hits": "hit_count", "confidence": "confidence"}[
        filters.sort
    ]
    rows = db.execute(
        f"""SELECT {ASSET} FROM memory_items WHERE {clause}
        AND ({states[status]}) AND (NOT %(dormant)s OR ({ACTIVE} AND {DORMANT}))
        ORDER BY {order} DESC,id LIMIT %(limit)s+1 OFFSET %(cursor)s""",
        p,
    ).fetchall()
    n = filters.limit
    return {
        "items": rows[:n],
        "dormant_count": counts.pop("dormant"),
        "status_counts": counts,
        "next_cursor": filters.cursor + n if len(rows) > n else None,
    }


def detail(db, s, item_id):
    p = {**s, "id": item_id}
    item = db.execute(
        f"SELECT {ASSET} FROM memory_items WHERE {WS} AND {VISIBLE} AND id=%(id)s", p
    ).fetchone()
    if not item:
        raise HTTPException(404, "memory_not_found")
    lineage = db.execute(
        f"""SELECT id,status,version,content FROM memory_items
        WHERE {WS} AND {VISIBLE} AND (superseded_by=%(id)s OR id IN
          (SELECT superseded_by FROM memory_items WHERE {WS} AND id=%(id)s))""",
        p,
    ).fetchall()
    batch = db.execute(
        f"""SELECT * FROM memory_consolidation_runs WHERE {WS}
        AND (result_memory_id=%(id)s OR %(id)s=ANY(source_memory_ids))
        ORDER BY created_at DESC LIMIT 1""",
        p,
    ).fetchone()
    return {"item": item, "lineage": lineage, "consolidation_run": batch}


def trace(db, s, minutes=60, run=None):
    where = WS + (
        " AND run_id=%(run)s" if run else " AND created_at>=now()-%(minutes)s*interval '1 minute'"
    )
    p = {**s, "minutes": minutes, "run": run}
    # 全量聚合与明细上限分开，避免活跃工作区把慢请求挤出分位数。
    extra = ",".join(
        f"sum((payload_json->'channel_hits'->>'{key}')::int) {key}"
        for key in ("lexical", "tag", "vector", "exact")
    )
    stats = db.execute(
        f"""SELECT stage,count(*) total,
       percentile_disc(0.95) WITHIN GROUP (ORDER BY latency_ms) p95,
       count(*) FILTER (WHERE outcome='skipped') skipped,
       count(*) FILTER (WHERE outcome='degraded') degraded,
       count(*) FILTER (WHERE outcome='rejected') rejected,
       count(*) FILTER (WHERE reason_code='contradiction') contradictions,
       sum((payload_json->>'tokens')::int) tokens,
       sum((payload_json->>'sources')::int) FILTER(WHERE event_type='consolidate') sources,
       count(*) FILTER (WHERE event_type='consolidate') merged,
       count(*) FILTER (WHERE event_type='purge') purges,
       count(*) FILTER (WHERE event_type='purge' AND payload_json->>'residue'='0') clean,
       {extra} FROM memory_audit_events WHERE {where} GROUP BY stage""",
        p,
    ).fetchall()
    nodes = dict.fromkeys(STAGES)
    for r in stats:
        r["per_minute"] = round(r["total"] / minutes, 2) if not run else None
        for k in ("skipped", "rejected", "degraded"):
            r[k + "_rate"] = percent(r[k], r["total"])
        r["compression"] = percent((r["sources"] or 0) - r["merged"], r["sources"])
        r["zero_residue"] = percent(r["clean"], r["purges"])
        nodes[r["stage"]] = r
    events = db.execute(
        f"""SELECT * FROM memory_audit_events WHERE {where}
        ORDER BY created_at DESC,id {"LIMIT 200" if not run else ""}""",
        p,
    ).fetchall()
    return {"nodes": nodes, "events": events}


def incidents(db, s, phase="", severity="", root_cause=""):
    rows = db.execute(
        f"""SELECT * FROM memory_ops_incidents WHERE {WS}
        ORDER BY updated_at DESC,id""",
        s,
    ).fetchall()
    return {
        "incidents": [
            r
            for r in rows
            if (not phase or phase == r["phase"])
            and (not severity or severity == r["severity"])
            and (not root_cause or root_cause == r["root_cause"])
        ],
        "phase_counts": Counter(r["phase"] for r in rows),
        "confirmed_root_causes": Counter(
            r["root_cause"]
            for r in rows
            if r["phase"] != "pending_review" and r["root_cause"] != "unconfirmed"
        ),
    }


def overview(db, s, series, days):
    p = {**s, "days": days, "series": series}
    rows = db.execute(
        f"""SELECT memory_tier,memory_type,content,embedding IS NOT NULL embedded,
        valid_to<now()+interval '7 days' soon,{DORMANT} dormant,
        conflict_state='confirmed' confirmed FROM memory_items WHERE {WS} AND {ACTIVE}
        ORDER BY created_at DESC""",
        s,
    ).fetchall()
    n = len(rows)
    types = Counter(r["memory_type"] for r in rows)
    health = {
        "coverage": percent(sum(r["embedded"] for r in rows), n),
        "dormant": percent(sum(r["dormant"] for r in rows), n),
        "conflicts": sum(r["confirmed"] for r in rows),
    }
    gates = db.execute(
        f"""SELECT reason_code,count(*) n FROM memory_audit_events WHERE {WS}
        AND created_at>now()-interval '7 days' AND outcome='rejected' AND stage='extract'
        GROUP BY reason_code""",
        s,
    ).fetchall()
    health["blocks"] = {r["reason_code"] or "other": r["n"] for r in gates}
    # 每日水位按当日末时点的有效窗和版本生命周期计算，流量由当日变更记录提供。
    trend = db.execute(
        f"""WITH dates AS (
        SELECT generate_series(current_date-29,current_date,interval '1 day') d
      ), stock AS (
        SELECT d::date AS day,count(*) FILTER (WHERE memory_tier='long_term') long_term,
          count(*) FILTER (WHERE memory_tier='mid_term') mid_term FROM dates LEFT JOIN
          (SELECT * FROM memory_items WHERE {WS}) m
          ON greatest(m.created_at,m.valid_from)<least(now(),d+interval '1 day')
          AND coalesce(least(m.valid_to,m.invalidated_at),'infinity')
            >=least(now(),d+interval '1 day')
        GROUP BY d
      ), flow AS (
        SELECT created_at::date AS day,
          count(*) FILTER (WHERE event_type='save' AND payload_json->>'operation'='ADD') added,
          count(*) FILTER (WHERE event_type IN ('explicit_correction','auto_correction')) replaced,
          sum((payload_json->>'count')::int) FILTER (WHERE event_type='expire') expired,
          sum((payload_json->>'scrubbed')::int) FILTER (WHERE event_type='purge') deleted
        FROM memory_audit_events WHERE {WS} AND created_at>=current_date-29 GROUP BY 1
      ) SELECT stock.*,coalesce(added,0) added,coalesce(replaced,0) replaced,
        coalesce(expired,0) expired,coalesce(deleted,0) deleted
        FROM stock LEFT JOIN flow USING(day) ORDER BY day""",
        p,
    ).fetchall()
    signal = db.execute(
        f"""SELECT count(DISTINCT run_id) total,
        count(DISTINCT run_id) FILTER(WHERE event_type='explicit_correction'
            OR reason_code='implicit_correction') corrections,
        count(*) FILTER(WHERE event_type IN ('extract_candidates','write_gate','relation')
            AND outcome<>'skipped') extracted,
        count(*) FILTER(WHERE event_type IN ('write_gate','relation')
            AND (outcome='rejected' OR reason_code='contradiction')) defects,
        count(*) FILTER(WHERE event_type='adherence' AND outcome IN ('ok','rejected')) judged,
        count(*) FILTER(WHERE event_type='adherence' AND outcome='rejected') ignored
        FROM memory_audit_events WHERE {WS} AND created_at>now()-%(days)s*interval '1 day'""",
        p,
    ).fetchone()
    replay = db.execute(
        f"""SELECT count(*) FILTER(WHERE replay_evidence_json ? 'candidate_ids') total,
        count(*) FILTER(WHERE baseline_reproduced AND candidate_passed) passed
        FROM memory_ops_incidents WHERE {WS}""",
        s,
    ).fetchone()
    batches = db.execute(
        f"""SELECT * FROM memory_eval_runs WHERE {WS} AND suite_kind=%(series)s
        AND (%(series)s<>'rolling_30d' OR created_at>=now()-interval '30 days')
        ORDER BY created_at DESC LIMIT 30""",
        p,
    ).fetchall()
    latest = batches[0] if batches else None
    diag = {
        "correction": percent(signal["corrections"], signal["total"]),
        "extract": percent(signal["defects"], signal["extracted"]),
        "conflict": percent(health["conflicts"], n),
        "recall": None,
        "apply": percent(signal["ignored"], signal["judged"]),
        "replay": percent(replay["passed"], replay["total"]),
    }
    offline = latest["stage_diagnostics_json"] if latest else {}
    return {
        "kpis": latest,
        "history": [
            {
                "date": r["created_at"],
                "mbvg": r["mbvg_score"],
                "mdrr": percent(r["mdrr_failed"], r["mdrr_total"]),
            }
            for r in batches
        ],
        "health": health,
        "waterline": {
            "long_term": sum(r["memory_tier"] == "long_term" for r in rows),
            "mid_term": sum(r["memory_tier"] == "mid_term" for r in rows),
            "expiring": sum(bool(r["soon"]) and r["memory_tier"] == "mid_term" for r in rows),
            "types": types,
            "samples": {r["memory_type"]: r["content"] for r in reversed(rows)},
        },
        "stage_diagnostics": {k: v if v is not None else offline.get(k) for k, v in diag.items()},
        "offline_metrics": [k for k, v in diag.items() if v is None and k in offline],
        "trends_30d": trend,
    }
