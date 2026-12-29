"""显式运行的 AC-05 PostgreSQL 验收。沿用 Agent 专用测试凭据和临时库夹具。"""

import json
from datetime import UTC, datetime
from uuid import uuid4

import psycopg
from compass_agent.dashboards import evolution
from compass_agent.runtime.entities import AgentRun, AgentSession
from compass_agent.schemas import TenantScope
from psycopg.rows import dict_row
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from ..test_agent_run import CHAT
from ..test_database_tools_integration import db
from ..test_database_tools_integration import targets as targets
from .runner import fingerprint, horizontal, sequence
from .samples import BLIND, FEEDBACK, FIRST, STATIC


def retail(targets):
    # 使用另一个临时库，评测进程只把渠道汇总行传给脚本。
    _, url = targets("retail_l30eval")
    expected = {sample.date: sample.rows() for sample in (*STATIC, FIRST, *BLIND)}
    with psycopg.connect(db.dsn(url)) as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SET LOCAL ROLE compass_agent_owner")
        cur.execute("""
            CREATE TEMP TABLE retail_orders (
              day date, region text, seq int, channel text, gmv_cent int,
              gross_cent int, net_cent int, spend_cent int
            ) ON COMMIT DROP
        """)
        # 每组拆成两笔 40% / 60% 的订单，以分存储，校验 SQL 聚合后与手工输入逐项相等。
        cur.executemany(
            "INSERT INTO retail_orders VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            [
                (
                    day,
                    row["region"],
                    index,
                    row["channel"],
                    row["gmv"] * weight,
                    row["gross_profit"] * weight,
                    row["net_profit"] * weight,
                    row["ad_spend"] * weight,
                )
                for day, rows in expected.items()
                for index, row in enumerate(rows)
                for weight in (40, 60)
            ],
        )
        data = {}
        for day in expected:
            data[day] = cur.execute(
                """
                SELECT day::text AS date, region, channel, SUM(gmv_cent)/100 AS gmv,
                       SUM(gross_cent)/100 AS gross_profit, SUM(net_cent)/100 AS net_profit,
                       SUM(spend_cent)/100 AS ad_spend
                FROM retail_orders WHERE day=%s
                GROUP BY day, region, seq, channel ORDER BY seq
                """,
                (day,),
            ).fetchall()
    assert data == expected
    return data


def feedback(engine):
    # 仅构造已结束的来源会话。入队、工作线程、配方加载与回滚全部调用生产接口。
    scope = CHAT.scope
    assert isinstance(scope, TenantScope)
    now = datetime.now(UTC)
    session_id, run_id = uuid4(), uuid4()
    with Session(engine) as tx, tx.begin():
        tx.add(
            AgentSession(
                id=session_id,
                tenant_id=scope.tenant_id,
                workspace_id=scope.workspace_id,
                owner_user_id=CHAT.actor_user_id,
                title="经营看板修订",
                created_at=now,
                updated_at=now,
            )
        )
        tx.flush()
        tx.add(
            AgentRun(
                id=run_id,
                session_id=session_id,
                request_id=uuid4(),
                ordinal=1,
                status="completed",
                created_at=now,
                finished_at=now,
                config_snapshot={},
                public_view={},
            )
        )
        tx.flush()
        job = evolution.enqueue(tx, CHAT, run_id, FEEDBACK)
        assert job is not None
    processed = evolution.process_one(engine)
    assert processed


def test_dashboard_acceptance(targets):
    data = retail(targets)
    url, _ = targets("l30eval")
    db.migrate()
    engine = create_engine(url)

    def read():
        with Session(engine) as tx, tx.begin():
            return evolution.view(tx, CHAT)

    def rollback(before, after):
        versions = {file["file_key"]: file["version_no"] for file in before["files"]}
        assert len(versions) == 3 and set(versions.values()) == {1}
        with Session(engine) as tx, tx.begin():
            for file in after["files"]:
                key = file["file_key"]
                if file["version_no"] != versions[key]:
                    assert file["version_no"] == 2
                    evolution.rollback(tx, CHAT, key, versions[key])

    try:
        static = horizontal(data)
        timeline = sequence(data, read, lambda: feedback(engine), rollback)
        print(json.dumps(dict(inputs=fingerprint(data), static=static, timeline=timeline)))
        scripts = static["scripts"]
        assert scripts["identity"] == scripts["first_pass"] == len(STATIC)
        assert scripts["first_pass"] > static["text"]["first_pass"]
        assert timeline["no_feedback"] == (0, 6)
        assert timeline["after_feedback"] == (6, 6)
        assert timeline["unrelated"] == timeline["rollback"] == [True, True]
        initial, evolved, restored = timeline["versions"]
        assert initial == restored and evolved == dict.fromkeys(initial, 2)
    finally:
        engine.dispose()
