"""PostgreSQL Retail 只读查询的可核验来源凭据采集与重验适配器。

设计边界（见 TECH_DESIGN.md §4.2）：
- 凭据完全由服务端在只读查询同一事务快照内投影产生，绝不信任模型参数或结果自报范围；
- 优先接收 ``database_query`` 通过 pglast AST 提取的权威基表列表，静态解析辅助补齐列名；
- 依据 ``information_schema.columns`` 动态判定各基表是否含 ``tenant_id`` / ``region_id``，
  兼容全部真实 Retail 表（如 ``channel_product_daily``、``order_header``、``cost_entry`` 等）；
- 读回历史、追问、恢复、SSE 重放或打开派生看板/报告时，以原只读角色重新调用真实签名
  ``sec.allowed(smallint, bigint)`` 与 ``has_column_privilege(..., 'SELECT')``；
  函数缺失或关键键为空一律 Fail-Closed 返回 ``False``。
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg import sql as psql

from compass_agent.context_runtime.contracts import AccessRef
from compass_agent.data_connections.transport import AuthorizedDatabaseBinding

MAX_REGION_KEYS_PER_REF = 64
MAX_COLUMNS_PER_REF = 64

_LINE_COMMENT_RE = re.compile(r"--[^\n]*")
_BLOCK_COMMENT_RE = re.compile(r"/\*[\s\S]*?\*/")
_STRING_LIT_RE = re.compile(r"'(?:''|[^'])*'")
# 支持无引号或双引号 schema.table（覆盖 FROM / JOIN / 逗号连接）
_SCHEMA_TABLE_RE = re.compile(
    r'(?:(?:"([a-z_][a-z0-9_]*)"|([a-z_][a-z0-9_]*))\s*\.\s*(?:"([a-z_][a-z0-9_]*)"|([a-z_][a-z0-9_]*)))',
    re.IGNORECASE,
)
_FROM_CLAUSE_RE = re.compile(
    r"\b(?:FROM|JOIN)\s+([^\n;()]+?)(?=\b(?:WHERE|GROUP|ORDER|LIMIT|OFFSET|HAVING|UNION|INTERSECT|EXCEPT|ON|USING|LEFT|RIGHT|INNER|OUTER|FULL|CROSS|JOIN)\b|\)|$)",
    re.IGNORECASE | re.DOTALL,
)
_IDENT_RE = re.compile(r'(?:"([a-z_][a-z0-9_]*)"|\b([a-z_][a-z0-9_]*)\b)', re.IGNORECASE)
_SQL_KEYWORDS = frozenset(
    {
        "select",
        "from",
        "where",
        "group",
        "by",
        "order",
        "limit",
        "offset",
        "as",
        "and",
        "or",
        "not",
        "in",
        "is",
        "null",
        "distinct",
        "on",
        "with",
        "case",
        "when",
        "then",
        "else",
        "end",
        "between",
        "date",
        "coalesce",
        "sum",
        "count",
        "avg",
        "min",
        "max",
        "abs",
        "filter",
        "desc",
        "asc",
        "join",
        "left",
        "right",
        "inner",
        "outer",
        "full",
        "cross",
        "having",
        "union",
        "all",
        "true",
        "false",
        "cast",
        "numeric",
        "bigint",
        "smallint",
        "integer",
        "text",
        "varchar",
        "using",
    }
)


@dataclass(frozen=True, slots=True)
class QueryLineage:
    """单条只读 SQL 静态提取出的基表、候选列集合与通配符/逗号连接风险标志。"""

    tables: tuple[str, ...]
    candidate_columns: tuple[str, ...]
    has_wildcard: bool = False
    has_comma_join: bool = False


def _strip_comments_and_literals(sql: str) -> str:
    """剥离 SQL 注释与单引号字面量，防止常量或注释干扰表/列提取。"""
    cleaned = _BLOCK_COMMENT_RE.sub(" ", sql)
    cleaned = _LINE_COMMENT_RE.sub(" ", cleaned)
    return _STRING_LIT_RE.sub(" ", cleaned)


def extract_query_lineage(sql: str) -> QueryLineage:
    """从只读 SELECT 语句提取引用的 schema.table 与完整候选标识符（不提前截断）。"""
    stripped = _strip_comments_and_literals(sql)
    tables: list[str] = []
    has_comma_join = False
    for clause_match in _FROM_CLAUSE_RE.finditer(stripped):
        segment = clause_match.group(1)
        if "," in segment:
            has_comma_join = True
        for tbl_match in _SCHEMA_TABLE_RE.finditer(segment):
            sch = (tbl_match.group(1) or tbl_match.group(2) or "").lower()
            tbl = (tbl_match.group(3) or tbl_match.group(4) or "").lower()
            rel = f"{sch}.{tbl}"
            if rel not in tables:
                tables.append(rel)

    # 补充扫描全句 schema.table（兼容括号内嵌套 FROM/JOIN）
    if not tables:
        for tbl_match in _SCHEMA_TABLE_RE.finditer(stripped):
            sch = (tbl_match.group(1) or tbl_match.group(2) or "").lower()
            tbl = (tbl_match.group(3) or tbl_match.group(4) or "").lower()
            if sch in {"core", "ops", "sec", "retail_course", "public"}:
                rel = f"{sch}.{tbl}"
                if rel not in tables:
                    tables.append(rel)

    table_parts = {part for tbl in tables for part in tbl.split(".")}
    idents: list[str] = []
    for match in _IDENT_RE.finditer(stripped):
        word = (match.group(1) or match.group(2) or "").lower()
        if not word or word in _SQL_KEYWORDS or word in table_parts:
            continue
        if word not in idents:
            idents.append(word)

    has_wildcard = bool(re.search(r"\*", stripped))
    return QueryLineage(
        tables=tuple(tables),
        candidate_columns=tuple(idents),
        has_wildcard=has_wildcard,
        has_comma_join=has_comma_join,
    )


def _ephemeral_ref(
    binding: AuthorizedDatabaseBinding,
    *,
    columns: tuple[str, ...] = (),
) -> AccessRef:
    """构造不可重开、不可跨步复用的一次性来源凭据（Fail-Closed 降级）。"""
    return AccessRef(
        tenant_id=str(binding.tenant_id),
        workspace_id=str(binding.workspace_id),
        binding=str(binding.connection_id or binding.workspace_id),
        revision=str(binding.revision),
        kind="ephemeral",
        role=binding.role,
        columns=columns,
    )


async def collect_retail_access_ref(
    cursor: Any,
    binding: AuthorizedDatabaseBinding,
    sql: str,
    *,
    relations: Sequence[str] | None = None,
    retail_tenant_id: int | None = None,
) -> AccessRef:
    """在当前只读事务快照内为查询生成可核验来源凭据；不可完整枚举或超限时降级为 ephemeral。

    注意：调用方可能已执行 ``SET LOCAL search_path = pg_catalog``，因此本函数内部全部系统目录
    查询均显式带 schema 限定（``pg_catalog.*`` / ``information_schema.*``）。
    """
    conn_key = str(binding.connection_id or binding.workspace_id)
    lineage = extract_query_lineage(sql)
    # 优先采用 pglast AST 提取的权威基表列表（对逗号连接、双引号和子查询免疫）
    if relations is not None:
        normalized_tables = tuple(
            dict.fromkeys(rel.strip().lower() for rel in relations if "." in rel)
        )
    else:
        if lineage.has_comma_join and not lineage.tables:
            return _ephemeral_ref(binding)
        normalized_tables = lineage.tables

    if not normalized_tables:
        return _ephemeral_ref(binding)

    # 1. 对每个基表查真实列名，先求完整交集再检查上限（避免截断漏掉后面的敏感列）
    candidate_set = set(lineage.candidate_columns)
    verified_columns: list[str] = []
    region_tables: list[str] = []
    tenant_tables: list[str] = []

    for rel in normalized_tables:
        schema_name, table_name = rel.split(".", 1)
        await cursor.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s",
            (schema_name, table_name),
        )
        real_cols = {str(row[0]).lower() for row in await cursor.fetchall()}
        if not real_cols:
            # 视图或无法核验列元数据的关系，按 Fail-Closed 降级为一次性来源
            return _ephemeral_ref(binding)
        if "tenant_id" in real_cols:
            if "region_id" in real_cols:
                region_tables.append(rel)
            else:
                tenant_tables.append(rel)
        matched = sorted(real_cols) if lineage.has_wildcard else sorted(real_cols & candidate_set)
        for col in matched:
            verified_columns.append(f"{rel}.{col}")

    if len(verified_columns) > MAX_COLUMNS_PER_REF:
        return _ephemeral_ref(binding)
    col_tuple = tuple(verified_columns)

    # 2. 探测真实 Retail 授权函数 sec.allowed(smallint, bigint)
    await cursor.execute(
        "SELECT pg_catalog.to_regprocedure('sec.allowed(smallint,bigint)') IS NOT NULL"
    )
    sec_row = await cursor.fetchone()
    has_sec_allowed = bool(sec_row and sec_row[0] is True)

    # 3. 涉及区域级 RLS 表时，在当前快照内采集实际可见 (tenant_id, region_id) 键集
    if region_tables:
        if not has_sec_allowed:
            return _ephemeral_ref(binding, columns=col_tuple)
        region_ids: set[int] = set()
        tenant_ids: set[int] = set()
        if retail_tenant_id is not None:
            tenant_ids.add(int(retail_tenant_id))
        for rel in region_tables:
            schema_name, table_name = rel.split(".", 1)
            stmt = psql.SQL("SELECT DISTINCT tenant_id, region_id FROM {}.{} LIMIT {}").format(
                psql.Identifier(schema_name),
                psql.Identifier(table_name),
                psql.Literal(MAX_REGION_KEYS_PER_REF + 1),
            )
            try:
                await cursor.execute(stmt)
                rows = await cursor.fetchall()
            except Exception:
                return _ephemeral_ref(binding, columns=col_tuple)
            if not rows or len(rows) > MAX_REGION_KEYS_PER_REF:
                return _ephemeral_ref(binding, columns=col_tuple)
            for t_val, r_val in rows:
                if t_val is None or r_val is None:
                    # 区域凭据中 NULL 区域键视为非法，退回一次性来源
                    return _ephemeral_ref(binding, columns=col_tuple)
                tenant_ids.add(int(t_val))
                region_ids.add(int(r_val))

        if len(tenant_ids) != 1 or not region_ids or len(region_ids) > MAX_REGION_KEYS_PER_REF:
            return _ephemeral_ref(binding, columns=col_tuple)
        return AccessRef(
            tenant_id=str(binding.tenant_id),
            workspace_id=str(binding.workspace_id),
            binding=conn_key,
            revision=str(binding.revision),
            kind="retail_region",
            role=binding.role,
            retail_tenant_id=next(iter(tenant_ids)),
            region_ids=tuple(sorted(region_ids)),
            columns=col_tuple,
        )

    # 4. 仅涉及租户级 RLS 表时，在当前快照采集唯一非空 tenant_id
    if tenant_tables:
        if not has_sec_allowed:
            return _ephemeral_ref(binding, columns=col_tuple)
        tenant_ids = set()
        if retail_tenant_id is not None:
            tenant_ids.add(int(retail_tenant_id))
        for rel in tenant_tables:
            schema_name, table_name = rel.split(".", 1)
            stmt = psql.SQL("SELECT DISTINCT tenant_id FROM {}.{} LIMIT 2").format(
                psql.Identifier(schema_name),
                psql.Identifier(table_name),
            )
            try:
                await cursor.execute(stmt)
                rows = await cursor.fetchall()
            except Exception:
                return _ephemeral_ref(binding, columns=col_tuple)
            if not rows or len(rows) > 1 or rows[0][0] is None:
                return _ephemeral_ref(binding, columns=col_tuple)
            tenant_ids.add(int(rows[0][0]))
        if len(tenant_ids) != 1:
            return _ephemeral_ref(binding, columns=col_tuple)
        return AccessRef(
            tenant_id=str(binding.tenant_id),
            workspace_id=str(binding.workspace_id),
            binding=conn_key,
            revision=str(binding.revision),
            kind="retail_tenant",
            role=binding.role,
            retail_tenant_id=next(iter(tenant_ids)),
            columns=col_tuple,
        )

    # 5. 非租户/区域 RLS 维表（例如日历/通用只读库）：若含已核验列则记录列级凭据，否则降级 ephemeral
    if col_tuple:
        return AccessRef(
            tenant_id=str(binding.tenant_id),
            workspace_id=str(binding.workspace_id),
            binding=conn_key,
            revision=str(binding.revision),
            kind="workspace",
            role=binding.role,
            columns=col_tuple,
        )
    return _ephemeral_ref(binding)


def _verify_retail_ref_sync(binding: AuthorizedDatabaseBinding, ref: AccessRef) -> bool:
    """以原只读角色重连数据源，核验角色身份、列级 SELECT 与 sec.allowed(smallint,bigint)。"""
    dsn = binding.dsn.get_secret_value()
    with psycopg.connect(
        dsn,
        autocommit=True,
        connect_timeout=3,
        options="-c default_transaction_read_only=on -c statement_timeout=3000",
    ) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT session_user, current_user")
            ident = cur.fetchone()
            if ident != (binding.role, binding.role):
                return False

            # 1. 核验每个涉及基表列仍具备 SELECT 权限
            for col_ref in ref.columns:
                parts = col_ref.rsplit(".", 1)
                if len(parts) != 2:
                    return False
                relation, col_name = parts
                cur.execute(
                    "SELECT pg_catalog.has_column_privilege(session_user, %s, %s, 'SELECT')",
                    (relation, col_name),
                )
                row = cur.fetchone()
                if not row or row[0] is not True:
                    return False

            # 2. 对 Retail 行级凭据强制核验 sec.allowed(smallint, bigint)，缺失即 Fail-Closed
            if ref.kind in {"retail_region", "retail_tenant"}:
                cur.execute(
                    "SELECT pg_catalog.to_regprocedure('sec.allowed(smallint,bigint)') IS NOT NULL"
                )
                has_sec_allowed = cur.fetchone()
                if not has_sec_allowed or has_sec_allowed[0] is not True:
                    return False
                if ref.retail_tenant_id is None:
                    return False
                if ref.kind == "retail_region":
                    if not ref.region_ids:
                        return False
                    for region_id in ref.region_ids:
                        cur.execute(
                            "SELECT sec.allowed(%s::smallint, %s::bigint)",
                            (ref.retail_tenant_id, region_id),
                        )
                        allowed = cur.fetchone()
                        if not allowed or allowed[0] is not True:
                            return False
                else:
                    cur.execute(
                        "SELECT sec.allowed(%s::smallint, NULL::bigint)",
                        (ref.retail_tenant_id,),
                    )
                    allowed = cur.fetchone()
                    if not allowed or allowed[0] is not True:
                        return False
    return True


async def verify_retail_access_ref(
    binding: AuthorizedDatabaseBinding,
    ref: AccessRef,
) -> bool:
    """异步包装只读重验函数，兼容 Windows ProactorEventLoop 与 Linux 事件循环。"""
    return await asyncio.to_thread(_verify_retail_ref_sync, binding, ref)
