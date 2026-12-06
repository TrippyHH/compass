"""第 15 课 Retail 工具的固定参数化 SQL。

只有表标识符来自已校验的绑定 schema；日期、租户、渠道等全部走绑定参数，
模型文本永远不会拼进 SQL。两个维度都先取最新 report_version，再按区间聚合。
"""

from __future__ import annotations

import re

_SCHEMA = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


def quote_schema(schema: str) -> str:
    """校验并引用 schema 标识符，防止绑定配置被当作 SQL 片段。"""

    if not _SCHEMA.match(schema):
        raise ValueError("invalid retail schema")
    return f'"{schema}"'


def latest_cte(schema: str) -> str:
    """按“租户+日期+渠道+SKU+区域”取每个分组最新的报表版本。"""

    return f"""
WITH latest AS (
    SELECT report_date, channel_id, sku_id, paid_amount_cent
    FROM (
        SELECT report_date, channel_id, sku_id, paid_amount_cent,
               row_number() OVER (
                   PARTITION BY tenant_id, report_date, channel_id, sku_id, region_id
                   ORDER BY report_version DESC
               ) AS rn
        FROM {quote_schema(schema)}.channel_product_daily
        WHERE tenant_id = %(tenant_id)s
          AND report_date >= %(range_start)s
          AND report_date < %(range_end)s
    ) ranked
    WHERE rn = 1
)
"""


def channel_sql(schema: str, *, compare: bool) -> str:
    """渠道维度：有比较段按变化绝对值排序，否则按基准段实付降序。"""

    aggregate = (
        "SUM(CASE WHEN report_date >= %(base_start)s AND report_date < %(base_end)s "
        "THEN paid_amount_cent ELSE 0 END) AS base_cent, "
        "SUM(CASE WHEN report_date >= %(cmp_start)s AND report_date < %(cmp_end)s "
        "THEN paid_amount_cent ELSE 0 END) AS compare_cent"
        if compare
        else "SUM(paid_amount_cent) AS base_cent, NULL::bigint AS compare_cent"
    )
    order = (
        "ORDER BY ABS(COALESCE(a.compare_cent, 0) - a.base_cent) DESC, c.channel_code ASC"
        if compare
        else "ORDER BY a.base_cent DESC, c.channel_code ASC"
    )
    return (
        latest_cte(schema)
        + f"""
, agg AS (
    SELECT channel_id, {aggregate}
    FROM latest
    GROUP BY channel_id
)
SELECT c.channel_code, c.channel_name, a.base_cent, a.compare_cent
FROM agg a
JOIN {quote_schema(schema)}.channel c
  ON c.tenant_id = %(tenant_id)s AND c.channel_id = a.channel_id
{order}
LIMIT 201
"""
    )


def product_sql(schema: str, *, compare: bool) -> str:
    """商品维度：先限定渠道，再经 sku → spu 聚合并按变化/实付排序。"""

    aggregate = (
        "SUM(CASE WHEN report_date >= %(base_start)s AND report_date < %(base_end)s "
        "THEN paid_amount_cent ELSE 0 END) AS base_cent, "
        "SUM(CASE WHEN report_date >= %(cmp_start)s AND report_date < %(cmp_end)s "
        "THEN paid_amount_cent ELSE 0 END) AS compare_cent"
        if compare
        else "SUM(paid_amount_cent) AS base_cent, NULL::bigint AS compare_cent"
    )
    order = (
        "ORDER BY ABS(COALESCE(SUM(a.compare_cent), 0) - SUM(a.base_cent)) DESC, sp.spu_code ASC"
        if compare
        else "ORDER BY SUM(a.base_cent) DESC, sp.spu_code ASC"
    )
    return (
        latest_cte(schema)
        + f"""
, agg AS (
    SELECT sku_id, {aggregate}
    FROM latest
    WHERE channel_id = (
        SELECT channel_id FROM {quote_schema(schema)}.channel
        WHERE tenant_id = %(tenant_id)s AND channel_code = %(channel_code)s
    )
    GROUP BY sku_id
)
SELECT sp.spu_code, sp.spu_name,
       SUM(a.base_cent) AS base_cent,
       SUM(a.compare_cent) AS compare_cent
FROM agg a
JOIN {quote_schema(schema)}.sku s
  ON s.tenant_id = %(tenant_id)s AND s.sku_id = a.sku_id
JOIN {quote_schema(schema)}.spu sp
  ON sp.tenant_id = %(tenant_id)s AND sp.spu_id = s.spu_id
GROUP BY sp.spu_code, sp.spu_name
{order}
LIMIT 201
"""
    )


def identity_sql() -> str:
    """每次查询在同一只读事务内核对登录角色、只读状态与事实表 RLS。"""

    return (
        "SELECT session_user, current_user, "
        "current_setting('transaction_read_only') AS read_only, "
        "row_security_active(to_regclass(%(table)s)) AS rls_active"
    )


__all__ = ["channel_sql", "identity_sql", "latest_cte", "product_sql", "quote_schema"]
