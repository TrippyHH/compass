"""在本机经营总部已配置的数据连接中仅执行只读对账，凭据不出进程。"""

from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
from compass_agent.data_connections.connections import DataConnections, database_binding
from compass_agent.data_connections.entities import DataConnection
from compass_agent.schemas import DataConnectionView, TenantScope
from compass_agent.settings import Settings
from dotenv import dotenv_values
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import DictRow, dict_row
from sqlalchemy import create_engine

ROOT = Path(__file__).resolve().parents[4]
OPTIONS = "-c default_transaction_read_only=on -c statement_timeout=15000"
LOCAL = {"127.0.0.1", "localhost"}


def load_binding():
    env = dotenv_values(ROOT / ".env")

    def internal(key):
        url = (env[key] or "").replace("postgresql+psycopg://", "postgresql://")
        if urlsplit(url).hostname not in LOCAL:
            raise ValueError("Not local")
        return psycopg.Connection[DictRow].connect(
            url, options=OPTIONS, connect_timeout=3, row_factory=dict_row
        )

    with internal("WEB_DATABASE_URL") as db:
        [workspace] = db.execute(
            "SELECT id,tenant_id FROM web.workspace "
            "WHERE slug='zongbu' AND name='经营总部' AND status='active'"
        ).fetchall()
    scope = TenantScope(
        kind="tenant", tenant_id=workspace["tenant_id"], workspace_id=workspace["id"]
    )
    with internal("DATABASE_URL") as db:
        [record] = db.execute(
            "SELECT * FROM data_connection WHERE workspace_id=%s AND tenant_id=%s "
            "AND engine='postgresql'",
            (scope.workspace_id, scope.tenant_id),
        ).fetchall()
    row = DataConnection(**record)
    if row.name != "retail:101" or row.host not in LOCAL:
        raise ValueError("Not retail")
    # 复用 Agent 对租户、工作区、连接的凭据绑定和端点白名单。禁止回退管理账号。
    settings = Settings(
        compass_model_encryption_key=env["COMPASS_MODEL_ENCRYPTION_KEY"] or "",
        compass_data_allowed_endpoints=env.get("COMPASS_DATA_ALLOWED_ENDPOINTS") or "",
        compass_retail_allowed_endpoints=env.get("COMPASS_RETAIL_ALLOWED_ENDPOINTS") or "",
    )
    engine = create_engine(env["DATABASE_URL"] or "")
    try:
        password = DataConnections(engine, settings)._password(scope, row)
    finally:
        engine.dispose()
    return database_binding(
        scope, DataConnectionView.model_validate(row, from_attributes=True), password
    )


@contextmanager
def retail():
    binding = load_binding()
    dsn = binding.dsn.get_secret_value()
    if conninfo_to_dict(dsn)["host"] not in LOCAL:
        raise ValueError("Not local")
    with psycopg.Connection[DictRow].connect(
        dsn, options=OPTIONS, connect_timeout=3, row_factory=dict_row
    ) as db:
        db.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        status = db.execute(
            """SELECT session_user=current_user AND session_user=%s AS bound,
        current_setting('transaction_read_only')='on' AS read_only, NOT rolsuper AND NOT
    rolbypassrls AS limited
        FROM pg_roles WHERE rolname=session_user""",
            (binding.role,),
        ).fetchone()
        if not status or not all(status.values()):
            raise RuntimeError("Identity mismatch")
        yield db, binding


MONTHS = ["2025-10", "2025-11"]
ENTRY_TYPES = ("revenue:DELIVERY", "revenue:RETURN_ACCEPTED", "cost:DELIVERY", "cost:RESTOCK")

# 单独按确认月读原账，不连接订单、渠道和其他分录。两个区间均左闭右开。
DIRECT = """
SELECT to_char(recognized_at AT TIME ZONE 'Asia/Shanghai','YYYY-MM') AS month,
       region_id, 'revenue:' || entry_type AS entry, count(*) AS n, sum(amount_cent)::bigint
    AS cents,
       count(*) FILTER (WHERE (entry_type='DELIVERY' AND amount_cent<=0) OR
    (entry_type='RETURN_ACCEPTED' AND amount_cent>=0)) AS bad
FROM retail_course.revenue_entry
WHERE tenant_id=101 AND recognized_at >= timestamptz '2025-10-01 00:00:00+08'
  AND recognized_at < timestamptz '2025-12-01 00:00:00+08'
GROUP BY 1,2,3
UNION ALL
SELECT to_char(recognized_at AT TIME ZONE 'Asia/Shanghai','YYYY-MM'), region_id, 'cost:' ||
    entry_type,
       count(*), sum(amount_cent)::bigint,
       count(*) FILTER(WHERE (entry_type='DELIVERY' AND amount_cent<=0) OR
    (entry_type='RESTOCK' AND amount_cent>=0))
FROM retail_course.cost_entry
WHERE tenant_id=101 AND recognized_at >= timestamptz '2025-10-01 00:00:00+08'
  AND recognized_at < timestamptz '2025-12-01 00:00:00+08'
GROUP BY 1,2,3
ORDER BY 1,2,3
"""

# 先合并分录，再按共同的订单单元和订单头解析渠道，避免正负分录笛卡尔相乘。
CHANNEL_SQL = """
WITH ledger AS (
 SELECT tenant_id,region_id,order_unit_id,'revenue:'||entry_type AS entry,amount_cent,
        recognized_at AT TIME ZONE 'Asia/Shanghai' AS local_time
 FROM retail_course.revenue_entry WHERE tenant_id=101
 UNION ALL
 SELECT tenant_id,region_id,order_unit_id,'cost:'||entry_type,amount_cent,
        recognized_at AT TIME ZONE 'Asia/Shanghai'
 FROM retail_course.cost_entry WHERE tenant_id=101
)
SELECT to_char(l.local_time,'YYYY-MM') AS month, l.region_id, c.channel_code, l.entry,
       count(*) AS n, sum(l.amount_cent)::bigint AS cents
FROM ledger l
JOIN retail_course.order_unit u ON
    (l.tenant_id,l.region_id,l.order_unit_id)=(u.tenant_id,u.region_id,u.order_unit_id)
JOIN retail_course.order_header h ON
    (u.tenant_id,u.region_id,u.order_id)=(h.tenant_id,h.region_id,h.order_id)
JOIN retail_course.channel c ON (h.tenant_id,h.channel_id)=(c.tenant_id,c.channel_id)
WHERE l.tenant_id=101 AND l.local_time>=timestamp '2025-10-01'
 AND l.local_time<timestamp '2025-12-01'
GROUP BY 1,2,3,4 ORDER BY 1,2,3,4
"""


def check_scope(db):
    [release] = db.execute("""SELECT
    release_id,schema_version,status,source_mode,order_start,order_end_exclusive,published_as_of
      FROM retail_course.dataset_release WHERE status='PUBLISHED'""").fetchall()
    assert (
        release["schema_version"] == "compass-retail-3"
        and release["source_mode"] == "PURE_SYNTHETIC"
    )
    assert (
        db.execute("SELECT count(*) AS n FROM retail_course.dataset_release").fetchone()["n"] == 1
    )
    perms = db.execute("""SELECT
    table_name,has_table_privilege('retail_course.'||table_name,'SELECT') readable,
        has_table_privilege('retail_course.'||table_name,'INSERT,UPDATE,DELETE,TRUNCATE') writable,
        has_any_column_privilege('retail_course.'||table_name,'INSERT,UPDATE') column_write,
        row_security_active(('retail_course.'||table_name)::regclass) rls
        FROM information_schema.tables WHERE table_schema='retail_course'
        AND table_name IN ('revenue_entry','cost_entry','order_header','order_unit',
            'geo_area','channel','order_fee')
        ORDER BY 1""").fetchall()
    assert len(perms) == 7 and all(
        t["readable"] and not t["writable"] and not t["column_write"] for t in perms
    )
    principal = db.execute(
        "SELECT count(*) n FROM retail_course.principal "
        "WHERE db_role=session_user AND tenant_id=101"
    ).fetchone()["n"]
    regions = {
        r["region_id"]: r["geo_name"]
        for r in db.execute(
            "SELECT region_id,geo_name FROM retail_course.geo_area "
            "WHERE tenant_id=101 AND geo_level='REGION' ORDER BY 1"
        )
    }
    channels = {
        r["channel_code"]: r["channel_name"]
        for r in db.execute(
            "SELECT channel_code,channel_name FROM retail_course.channel "
            "WHERE tenant_id=101 ORDER BY 1"
        )
    }
    assert len(regions) == 7 and len(channels) == 7 and channels["MINIAPP"] == "微信小程序"
    return release, perms, principal, regions, channels


def verify(direct, channel):
    # 保留各分录类型的原始正负号，严格比对每个大区的分录笔数与金额。
    expected = {(r["month"], r["region_id"], r["entry"]): (r["n"], r["cents"]) for r in direct}
    assert all(row["entry"] in ENTRY_TYPES and not row["bad"] for row in direct)
    received = {}
    for r in channel:
        key = (r["month"], r["region_id"], r["entry"])
        n, c = received.get(key, (0, 0))
        received[key] = (n + r["n"], c + r["cents"])
    assert received == expected


def pct(a, b):
    return round(Decimal(a) * 100 / Decimal(b), 8) if b else None


def totals(rows):
    amounts = {k: sum(r["cents"] for r in rows if r["entry"] == k) for k in ENTRY_TYPES}
    sales, returns, costs, restocks = amounts.values()
    rev = sales + returns
    cost = costs + restocks
    result = dict(
        entry_cent=amounts,
        entries=sum(r["n"] for r in rows),
        net_revenue_cent=rev,
        net_cost_cent=cost,
        gross_profit_cent=rev - cost,
        margin_pct=pct(rev - cost, rev),
        cost_share_pct=pct(cost, rev),
        returns_to_net_cost_pct=pct(-returns, cost),
        returns_to_delivered_revenue_pct=pct(-returns, sales),
        restock_to_delivered_cost_pct=pct(-restocks, costs),
    )
    return result


def aggregate(rows, channels):
    result = {}
    for m in MONTHS:
        group = [r for r in rows if r["month"] == m]
        totals_m = totals(group)
        details = {}
        for code in channels:
            values = totals([r for r in group if r["channel_code"] == code])
            values["contribution_pp"] = pct(
                values["gross_profit_cent"], totals_m["net_revenue_cent"]
            )
            details[code] = values
        totals_m["channels"] = details
        result[m] = totals_m
    return result


def baseline():
    with retail() as (db, binding):
        release, perms, principal, regions, channels = check_scope(db)
        direct = db.execute(DIRECT).fetchall()
        split = db.execute(CHANNEL_SQL).fetchall()
        verify(direct, split)
        for m in MONTHS:
            for source in ["revenue:", "cost:"]:
                assert {
                    r["region_id"]
                    for r in direct
                    if r["month"] == m and r["entry"].startswith(source)
                } == set(regions)
        by_region = {
            name: aggregate([r for r in split if r["region_id"] == i], channels)
            for i, name in regions.items()
        }
        east = by_region["华东"]
        national = aggregate(split, channels)
        a, b = [east[m] for m in MONTHS]
        delta = {
            k: b["channels"][k]["contribution_pp"] - a["channels"][k]["contribution_pp"]
            for k in channels
        }
        total_delta = b["margin_pct"] - a["margin_pct"]
        assert abs(sum(delta.values()) - total_delta) < Decimal("0.000001")
        fees = db.execute("""SELECT to_char(recognized_at AT TIME ZONE
    'Asia/Shanghai','YYYY-MM') AS month,
        region_id,fee_type,sum(amount_cent)::bigint AS cents,count(*) AS entries
        FROM retail_course.order_fee WHERE tenant_id=101
        AND recognized_at >= timestamptz '2025-10-01 00:00:00+08' AND
    recognized_at<timestamptz '2025-12-01 00:00:00+08'
        GROUP BY 1,2,3 ORDER BY 1,2,3""").fetchall()
        return dict(
            release=release,
            tenant=101,
            connection_revision=binding.revision,
            timezone="Asia/Shanghai",
            table_permissions=perms,
            principal_rows=principal,
            regions=regions,
            channel_names=channels,
            direct=direct,
            channels=split,
            by_region=by_region,
            national=national,
            east=east,
            east_change_pp=total_delta,
            east_channel_delta_pp=delta,
            east_top_drag=min(delta, key=lambda code: delta[code]),
            order_fees=fees,
        )
