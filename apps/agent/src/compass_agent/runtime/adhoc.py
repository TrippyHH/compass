"""受控 Retail 临时查数：授权目录与单条只读 SELECT。

文本校验只是纵深防御；真正的边界由精确绑定、专用只读角色、只读事务、
statement_timeout 和行/字节上限共同承担。
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from compass_agent.schemas import (
    AdhocQueryColumn,
    AdhocQueryResponse,
    RetailCatalog,
    RetailColumn,
    RetailTable,
    TrustedContext,
)

from . import retail

MAX_ROWS = 50
MAX_BYTES = 4096
MAX_COLUMNS = 32
MAX_TABLES = 40
MAX_COLUMNS_PER_TABLE = 80
MAX_VALUE_CHARS = 200
CATALOG_BYTES = 8192

_READ = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)
_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|grant|revoke|truncate|copy|"
    r"call|do|set|reset|vacuum|analyze|merge|into|listen|notify|prepare|"
    r"execute|deallocate|lock|begin|commit|rollback|savepoint)\b",
    re.IGNORECASE,
)
_PG_FUNCTION = re.compile(r"\bpg_[a-z0-9_]+\s*\(", re.IGNORECASE)
_OIDS = {
    16: "boolean",
    20: "bigint",
    21: "smallint",
    23: "integer",
    25: "text",
    700: "real",
    701: "double precision",
    1042: "char",
    1043: "varchar",
    1082: "date",
    1114: "timestamp",
    1184: "timestamptz",
    1700: "numeric",
}


class AdhocError(Exception):
    """可回传给浏览器或模型的类型化临时查数错误。"""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or "临时查数未能完成。"
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class AdhocQuery:
    sql: str
    max_rows: int


CatalogImpl = Callable[[retail.RetailBinding], Awaitable[list[tuple]]]
QueryImpl = Callable[
    [retail.RetailBinding, str, int], Awaitable[tuple[list[tuple], list[tuple], bool]]
]


def validate_sql(sql: str) -> str:
    """校验并归一化单条 SELECT/WITH；拒绝多语句与写操作。"""

    if not isinstance(sql, str):
        raise AdhocError("invalid_sql", "SQL 必须是文本。")
    text = sql.strip()
    if not text or len(text) > 8000:
        raise AdhocError("invalid_sql", "SQL 长度需要在 1～8000 字之间。")
    if not _READ.match(text):
        raise AdhocError("invalid_sql", "只支持单条 SELECT 或 WITH 查询。")
    body = text[:-1].rstrip() if text.endswith(";") else text
    visible = _strip_literals(body)
    if ";" in visible:
        raise AdhocError("invalid_sql", "只允许一条语句，不能包含分号分隔的多条 SQL。")
    if _FORBIDDEN.search(visible):
        raise AdhocError("invalid_sql", "查询包含写操作或不允许的语句。")
    if _PG_FUNCTION.search(visible):
        raise AdhocError("invalid_sql", "查询不能调用 pg_ 系统函数。")
    return body


def _strip_literals(sql: str) -> str:
    """移除字符串字面量与注释，避免关键字/分号被误判或隐藏语句。"""

    out: list[str] = []
    index = 0
    length = len(sql)
    while index < length:
        char = sql[index]
        if char == "'":
            index += 1
            while index < length:
                if sql[index] == "'":
                    if index + 1 < length and sql[index + 1] == "'":
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            out.append("''")
            continue
        if char == "-" and index + 1 < length and sql[index + 1] == "-":
            while index < length and sql[index] != "\n":
                index += 1
            out.append(" ")
            continue
        if char == "/" and index + 1 < length and sql[index + 1] == "*":
            index += 2
            while index + 1 < length and not (sql[index] == "*" and sql[index + 1] == "/"):
                index += 1
            index += 2
            out.append(" ")
            continue
        out.append(char)
        index += 1
    return "".join(out)


class AdhocQueryService:
    """共享 Retail 绑定与只读 DSN 的临时查数服务；可注入受控实现。"""

    def __init__(
        self,
        retail_service: retail.RetailService,
        *,
        catalog_impl: CatalogImpl | None = None,
        query_impl: QueryImpl | None = None,
        max_rows: int = MAX_ROWS,
        max_bytes: int = MAX_BYTES,
    ) -> None:
        self.retail = retail_service
        self._catalog_impl = catalog_impl
        self._query_impl = query_impl
        self.max_rows = max_rows
        self.max_bytes = max_bytes

    def binding_for(self, context: TrustedContext) -> retail.RetailBinding:
        binding = self.retail.binding_for(context)
        if binding is None:
            raise AdhocError("retail_unavailable", "当前工作区没有可用的零售只读连接。")
        return binding

    async def catalog(self, context: TrustedContext) -> RetailCatalog:
        binding = self.binding_for(context)
        try:
            rows = (
                await self._catalog_impl(binding)
                if self._catalog_impl is not None
                else await self._catalog_pg(binding)
            )
        except AdhocError:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise AdhocError("query_failed", "读取授权目录失败，请稍后重试。") from exc
        tables: list[RetailTable] = []
        grouped: dict[str, list[RetailColumn]] = {}
        order: list[str] = []
        for row in rows:
            name = str(row[0])
            if name not in grouped:
                if len(order) >= MAX_TABLES:
                    break
                order.append(name)
                grouped[name] = []
            if len(grouped[name]) < MAX_COLUMNS_PER_TABLE:
                grouped[name].append(RetailColumn(name=str(row[1]), data_type=str(row[2])[:80]))
        for name in order:
            tables.append(RetailTable(name=name, columns=grouped[name]))
        catalog = RetailCatalog(
            schema_name=binding.schema,
            release=binding.release,
            tables=tables,
            truncated=len(order) >= MAX_TABLES and len(rows) > 0,
        )
        return _bounded_catalog(catalog)

    async def query(self, context: TrustedContext, sql: str) -> AdhocQueryResponse:
        binding = self.binding_for(context)
        body = validate_sql(sql)
        started = time.monotonic()
        try:
            columns, rows, truncated = (
                await self._query_impl(binding, body, self.max_rows)
                if self._query_impl is not None
                else await self._query_pg(binding, body)
            )
        except AdhocError:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise AdhocError("query_failed", "查询执行失败，请检查 SQL 后重试。") from exc
        if len(columns) > MAX_COLUMNS:
            raise AdhocError("result_limit", "结果列数超过上限。")
        trimmed = [
            AdhocQueryColumn(name=_column_name(column), data_type=_type_name(_column_oid(column)))
            for column in columns
        ]
        values = [[_cell(value) for value in row[:MAX_COLUMNS]] for row in rows[: self.max_rows]]
        response = AdhocQueryResponse(
            columns=trimmed,
            rows=values,
            row_count=len(values),
            truncated=truncated or len(rows) > self.max_rows,
            duration_ms=max(0, int((time.monotonic() - started) * 1000)),
        )
        bounded = _bounded_response(response, self.max_bytes)
        if bounded is None:
            raise AdhocError("result_limit", "结果内容超过 4 KiB 上限，请减少返回列或值。")
        return bounded

    async def _catalog_pg(self, binding: retail.RetailBinding) -> list[tuple]:
        import psycopg

        conn = None
        try:
            conn = await psycopg.AsyncConnection.connect(
                self.retail.config.dsn or "", connect_timeout=3
            )
            async with conn.transaction():
                await conn.execute("SET TRANSACTION READ ONLY")
                await conn.execute("SET LOCAL statement_timeout = '5s'")
                await self._check_identity(conn, binding)
                tables = await conn.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = %(schema)s AND table_type = 'BASE TABLE' "
                    "ORDER BY table_name LIMIT %(limit)s",
                    {"schema": binding.schema, "limit": MAX_TABLES + 1},
                )
                names = [row[0] for row in await tables.fetchall()]
                if not names:
                    return []
                cursor = await conn.execute(
                    "SELECT table_name, column_name, data_type "
                    "FROM information_schema.columns "
                    "WHERE table_schema = %(schema)s AND table_name = ANY(%(tables)s) "
                    "ORDER BY table_name, ordinal_position",
                    {"schema": binding.schema, "tables": names[:MAX_TABLES]},
                )
                return list(await cursor.fetchall())
        finally:
            if conn is not None and not conn.closed:
                try:
                    await conn.close()
                except Exception:
                    pass

    async def _query_pg(
        self, binding: retail.RetailBinding, sql: str
    ) -> tuple[Sequence[object], Sequence[tuple], bool]:
        from typing import LiteralString, cast

        import psycopg
        from psycopg import sql as pg_sql

        conn = None
        try:
            conn = await psycopg.AsyncConnection.connect(
                self.retail.config.dsn or "", connect_timeout=3
            )
            async with conn.transaction():
                await conn.execute("SET TRANSACTION READ ONLY")
                await conn.execute("SET LOCAL statement_timeout = '5s'")
                await conn.execute("SET LOCAL idle_in_transaction_session_timeout = '8s'")
                await self._check_identity(conn, binding)
                cursor = await conn.execute(pg_sql.SQL(cast(LiteralString, sql)))
                description = cursor.description or []
                rows = await cursor.fetchmany(self.max_rows + 1)
                truncated = len(rows) > self.max_rows
                return list(description), list(rows[: self.max_rows]), truncated
        except psycopg.errors.QueryCanceled as exc:
            raise AdhocError("query_failed", "查询超过 5 秒时限。") from exc
        except psycopg.Error as exc:
            raise AdhocError("query_failed", "查询执行失败，请检查 SQL。") from exc
        finally:
            if conn is not None and not conn.closed:
                try:
                    await conn.close()
                except Exception:
                    pass

    async def _check_identity(self, conn, binding: retail.RetailBinding) -> None:
        row = await (
            await conn.execute(
                "SELECT session_user, current_user, "
                "current_setting('transaction_read_only') AS read_only"
            )
        ).fetchone()
        if row is None:
            raise AdhocError("identity_rejected", "只读身份校验失败。")
        session_user, current_user, read_only = row
        if (
            str(session_user) != binding.role
            or str(current_user) != binding.role
            or str(read_only).lower() not in {"on", "true", "1"}
        ):
            raise AdhocError("identity_rejected", "只读身份校验失败。")


def _column_name(column: object) -> str:
    name = getattr(column, "name", None)
    if name is not None:
        return str(name)[:63]
    try:
        return str(column[0])[:63]  # type: ignore[index]
    except Exception:
        return "column"


def _column_oid(column: object) -> object:
    oid = getattr(column, "type_code", None)
    if oid is not None:
        return oid
    try:
        return column[1]  # type: ignore[index]
    except Exception:
        return 0


def _cell(value: object) -> str:
    if value is None:
        return ""
    text = str(value)
    return text[:MAX_VALUE_CHARS]


def _type_name(oid: object) -> str:
    try:
        value = int(str(oid))
    except (TypeError, ValueError):
        return "unknown"
    return _OIDS.get(value, f"oid:{value}")


def _bounded_response(response: AdhocQueryResponse, max_bytes: int) -> AdhocQueryResponse | None:
    rows = list(response.rows)
    while True:
        candidate = response.model_copy(update={"rows": rows, "row_count": len(rows)})
        if len(candidate.model_dump_json().encode("utf-8")) <= max_bytes:
            candidate.truncated = response.truncated or len(rows) < len(response.rows)
            return candidate
        if not rows:
            return None
        rows = rows[:-1]


def _bounded_catalog(catalog: RetailCatalog) -> RetailCatalog:
    tables = list(catalog.tables)
    while tables:
        candidate = catalog.model_copy(update={"tables": tables})
        if len(candidate.model_dump_json().encode("utf-8")) <= CATALOG_BYTES:
            candidate.truncated = catalog.truncated or len(tables) < len(catalog.tables)
            return candidate
        tables = tables[:-1]
    return catalog.model_copy(update={"tables": [], "truncated": True})


__all__ = ["AdhocError", "AdhocQueryService", "validate_sql"]
