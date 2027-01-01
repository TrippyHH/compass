"""隔离库夹具。自动归档不会生成已过期、共享或跨租户样本，故在迁移角色下直接铺设版本事实。"""

import json
import os
import re
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
from compass_agent.memory.client import MemoryClientScope, MemoryServiceClient

CASES = json.loads(Path(__file__).with_name("cases.json").read_text(encoding="utf8"))
DATES = {
    "M02": ("2025-10-01", "2027-01-01"),
    "M03": ("2025-11-20", "2027-01-01"),
    "M11": ("2025-09-01", "2025-10-01"),
}


@contextmanager
def seeded(scope: MemoryClientScope, docs):
    url = os.environ["MEMORY_MIGRATION_DATABASE_URL"]
    target = urlsplit(url)
    assert target.hostname == "127.0.0.1" and target.username == "compass_memory_migrator"
    assert re.fullmatch(r"/compass_memory_test_[a-z0-9_]+", target.path)
    ids = {key: str(uuid4()) for key in CASES["seeds"]}
    # M10 要先插入现行版，才能在历史版引用它。只清理本次生成的 UUID。
    with psycopg.connect(url) as db:
        for key, row in reversed(CASES["seeds"].items()):
            start, end = DATES.get(key, ("2025-11-25", None))
            status = {"M11": "expired", "M10-v1": "superseded"}.get(key, "active")
            prior = key == "M10-v1"
            db.execute(
                """
            INSERT INTO memory_items(id,tenant_id,workspace_id,user_id,scope_level,
                memory_type,memory_tier,content,content_hash,source_run_id,evidence_snippet,
                entity_tags,source_type,confidence,created_at,valid_from,valid_to,status,
                superseded_by,version,embedding,invalidated_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s,%s,
                    %s,%s,%s::vector,%s)""",
                (
                    ids[key],
                    scope.tenant if key != "M13" else str(uuid4()),
                    scope.workspace,
                    scope.user if key != "M12" else str(uuid4()),
                    "workspace" if key in {"M02", "M11", "M13"} else "user",
                    row["memory_type"],
                    "mid_term" if end else "long_term",
                    row["content"],
                    uuid4().hex,
                    row.get("source_run_id"),
                    row.get("evidence_snippet"),
                    json.dumps(row["entity_tags"]),
                    row.get("source_type", "explicit"),
                    row.get("confidence", 1),
                    start,
                    start,
                    end,
                    status,
                    ids["M10-v2"] if prior else None,
                    2 if key == "M10-v2" else 1,
                    str(docs[key]),
                    "2025-11-26" if prior else None,
                ),
            )
    try:
        yield ids
    finally:
        with psycopg.connect(url) as db:
            db.execute("DELETE FROM memory_items WHERE id=ANY(%s::uuid[])", (list(ids.values()),))


def client_for(scope, embed):
    base = os.environ["MEMORY_API_URL"]
    assert re.fullmatch(r"http://127\.0\.0\.1:\d+", base)
    return MemoryServiceClient(
        scope, base, os.environ["MEMORY_INTERNAL_TOKEN"], version=2, embed=embed
    )
