"""Ad hoc PostgreSQL reads under the workspace's restricted Retail login."""

import asyncio
import json
import re
from dataclasses import dataclass
from string import punctuation
from typing import Annotated, Any, Literal

import psycopg
from pglast import ast, parse_sql
from pglast.parser import ParseError
from pglast.stream import RawStream
from pglast.visitors import Visitor, referenced_relations
from pydantic import Field, TypeAdapter

from compass_agent.execution_context import uuid4
from compass_agent.schemas import (
    RUN_STREAM_LIMITS,
    RunContractModel,
    RunToolError,
    RunUUID,
    ToolCall,
    ToolDefinition,
    ToolFunction,
)
from compass_agent.tools.builtin.retail.handler import (
    RetailBinding,
    RetailIdentityMismatch,
    parse_tool_arguments,
    read_retail,
)
from compass_agent.tools.contracts import ToolControl

DATABASE_QUERY = "database_query"
SUBMIT_DATABASE_RESULT = "submit_database_result"
MAX_ROWS = 50
MAX_RESULT_BYTES = 4096

_FUNCTIONS = frozenset(
    """
    abs avg array_agg array_length array_to_string btrim ceil ceiling char_length concat
    concat_ws corr count cume_dist date_part date_trunc dense_rank extract first_value floor
    greatest json_agg json_build_object jsonb_agg jsonb_build_object lag last_value lead least
    left length lower lpad ltrim max min mod now nth_value ntile nullif percentile_cont
    percentile_disc
    position rank replace right round row_number rpad rtrim split_part stddev stddev_pop stddev_samp
    string_agg strpos substr substring sum to_char trim trunc upper variance var_pop var_samp
""".split()
)
_TYPES = frozenset(
    """
    bool bpchar date float4 float8 int2 int4 int8 interval json jsonb numeric text time timestamp
    timestamptz timetz uuid varchar
""".split()
)

_CATALOG = """
    FROM pg_catalog.pg_class c
    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname IN ('core', 'ops') AND c.relkind IN ('r', 'p')
      AND pg_catalog.has_schema_privilege(n.oid, 'USAGE')
      AND pg_catalog.has_any_column_privilege(c.oid, 'SELECT')
"""
_TABLES = "SELECT n.nspname AS schema, c.relname AS table " + _CATALOG + " ORDER BY 1, 2 OFFSET %s"
_COLUMNS = """
    SELECT column_name, data_type, is_nullable
    FROM information_schema.columns
    WHERE table_schema = %s AND table_name = %s
      AND pg_catalog.has_column_privilege(
        pg_catalog.format('%%I.%%I', table_schema, table_name), column_name, 'SELECT'
      )
    ORDER BY ordinal_position OFFSET %s
"""
_ALLOWED_RELATIONS = (
    """
    SELECT pg_catalog.quote_ident(n.nspname) || '.' || pg_catalog.quote_ident(c.relname),
        CASE WHEN n.nspname = 'core' AND NOT EXISTS (
            SELECT FROM pg_catalog.pg_class system_table
            JOIN pg_catalog.pg_namespace system_schema
              ON system_schema.oid = system_table.relnamespace
            WHERE system_schema.nspname = 'pg_catalog' AND system_table.relname = c.relname
        ) THEN pg_catalog.quote_ident(c.relname) END
"""
    + _CATALOG
    + """
    AND (pg_catalog.quote_ident(n.nspname) || '.' || pg_catalog.quote_ident(c.relname) = ANY(%s)
        OR pg_catalog.quote_ident(c.relname) = ANY(%s))
"""
)


class ListTables(RunContractModel):
    op: Literal["list_tables"]
    offset: int = Field(default=0, ge=0, le=10_000)


class DescribeTable(RunContractModel):
    op: Literal["describe_table"]
    schema_name: Literal["core", "ops"] = Field(alias="schema")
    table: str = Field(min_length=1, max_length=63)
    offset: int = Field(default=0, ge=0, le=10_000)


class ReadSql(RunContractModel):
    op: Literal["query"]
    sql: str = Field(min_length=1, max_length=8192)


class SubmitDatabaseResult(RunContractModel):
    result_id: RunUUID = Field(alias="resultId")


DATABASE_ACTION = TypeAdapter(
    Annotated[ListTables | DescribeTable | ReadSql, Field(discriminator="op")]
)


def database_input_preview(call: ToolCall) -> str | None:
    try:
        action = DATABASE_ACTION.validate_python(parse_tool_arguments(call.function.arguments))
    except (ValueError, RecursionError):
        return None
    preview = action.model_dump_json(by_alias=True, exclude_unset=True)
    return preview if len(preview.encode()) <= RUN_STREAM_LIMITS["toolInputBytes"] else None


def database_tools() -> tuple[ToolDefinition, ToolDefinition]:
    return (
        ToolDefinition(
            function=ToolFunction(
                name=DATABASE_QUERY,
                description=(
                    "列出可查询的表、查看字段，或执行一条只读 PostgreSQL SELECT。"
                    "默认 schema 为 core。最多返回 50 行、4 KiB。"
                ),
                parameters={"type": "object", **DATABASE_ACTION.json_schema(by_alias=True)},
            )
        ),
        ToolDefinition(
            function=ToolFunction(
                name=SUBMIT_DATABASE_RESULT,
                description="发布本轮数据库查询结果，将观察中的 resultId 原样传入。",
                parameters=SubmitDatabaseResult.model_json_schema(by_alias=True),
            )
        ),
    )


class SqlRejected(ValueError):
    pass


class ReadOnlySql(Visitor):
    def visit_SelectStmt(self, _ancestors, node):
        if node.intoClause or node.lockingClause:
            raise SqlRejected()

    def visit_CommonTableExpr(self, _ancestors, node):
        if not isinstance(node.ctequery, ast.SelectStmt):
            raise SqlRejected()

    def visit_FuncCall(self, _ancestors, node):
        path = tuple(name.sval for name in node.funcname)
        if path[:-1] not in ((), ("pg_catalog",)) or path[-1] not in _FUNCTIONS:
            raise SqlRejected()
        node.funcname = (ast.String(sval="pg_catalog"), node.funcname[-1])

    def visit_TypeName(self, _ancestors, node):
        path = tuple(name.sval for name in node.names)
        if path[:-1] not in ((), ("pg_catalog",)) or path[-1] not in _TYPES:
            raise SqlRejected()
        node.names = (ast.String(sval="pg_catalog"), node.names[-1])

    def visit_A_Expr(self, _ancestors, node):
        self._check_operator(node.name)

    def visit_SortBy(self, _ancestors, node):
        self._check_operator(node.useOp)

    def visit_RangeTableSample(self, _ancestors, _node):
        raise SqlRejected()

    def visit_CollateClause(self, _ancestors, node):
        self._check_operator(node.collname)

    @staticmethod
    def _check_operator(names):
        if names and tuple(name.sval for name in names[:-1]) not in ((), ("pg_catalog",)):
            raise SqlRejected()


def parse_read_sql(text: str) -> tuple[str, list[str]]:
    try:
        statements = parse_sql(text)
        if len(statements) != 1 or not isinstance(statements[0].stmt, ast.SelectStmt):
            raise SqlRejected()
        statement = statements[0].stmt
        ReadOnlySql()(statement)
        return RawStream()(statement), sorted(referenced_relations(statement))
    except (ParseError, RecursionError, ValueError) as error:
        raise SqlRejected() from error


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True, slots=True)
class DatabaseResult:
    id: str
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    truncated: bool
    next_offset: int | None = None

    def observation(self, *, include_result_id: bool = True) -> str:
        payload = {
            "status": "ok",
            "columns": self.columns,
            "rows": self.rows,
            "truncated": self.truncated,
        }
        if include_result_id:
            payload["resultId"] = self.id
        if self.next_offset is not None:
            payload["nextOffset"] = self.next_offset
        return _json(payload)

    def answer(self) -> str:
        def cell(value: Any) -> str:
            text = "NULL" if value is None else value if isinstance(value, str) else _json(value)
            return "".join(
                f"\\{char}" if char in punctuation else char for char in " ".join(text.split())
            )

        lines = [f"查询结果（显示 {len(self.rows)} 行）"]
        if self.rows:
            lines.extend(
                (
                    "",
                    "| " + " | ".join(map(cell, self.columns)) + " |",
                    "| " + " | ".join("---" for _ in self.columns) + " |",
                )
            )
            lines.extend("| " + " | ".join(map(cell, row)) + " |" for row in self.rows)
        elif not self.truncated:
            lines.append("\n查询没有返回记录。")
        if self.truncated:
            lines.append("\n结果已截断，每次最多返回 50 行和 4 KiB。")
        if self.next_offset is not None:
            lines.append(f"下一页从第 {self.next_offset + 1} 条开始。")
        return "\n".join(lines)


class JsonPairs(list[tuple[str, Any]]):
    """Keep duplicate column labels and distinguish JSON objects from arrays."""


def _json_value(value: Any) -> Any:
    if isinstance(value, JsonPairs):
        return {key: _json_value(item) for key, item in value}
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    return value


def _bounded_result(raw_rows: list[tuple[str]], offset: int | None) -> DatabaseResult:
    result_id = str(uuid4())
    columns: tuple[str, ...] = ()
    rows: list[tuple[Any, ...]] = []
    for (raw,) in raw_rows[:MAX_ROWS]:
        if len(raw.encode()) > MAX_RESULT_BYTES:
            break
        decoded = json.loads(raw, object_pairs_hook=JsonPairs, parse_float=str)
        if not rows:
            columns = tuple(name for name, _ in decoded)
        row = tuple(_json_value(value) for _, value in decoded)
        next_offset = offset + len(rows) + 1 if offset is not None else None
        candidate = DatabaseResult(result_id, columns, (*rows, row), False, next_offset)
        if len(candidate.observation().encode()) > MAX_RESULT_BYTES:
            if not rows:
                columns = ()
            break
        rows.append(row)
    truncated = len(raw_rows) > len(rows)
    next_offset = offset + len(rows) if offset is not None and truncated and rows else None
    return DatabaseResult(result_id, columns, tuple(rows), truncated, next_offset)


def database_request(question: str) -> bool:
    return bool(
        re.search(
            r"(?<![A-Za-z0-9_])(?:SQL|SELECT)(?![A-Za-z0-9_])|数据表|表结构|哪些表|列出.{0,6}表|表的字段",
            question,
            re.I,
        )
    )


async def query_database(
    call: ToolCall, binding: RetailBinding, control: ToolControl
) -> DatabaseResult | RunToolError:
    from compass_agent.execution_context import recorded

    return await recorded(
        "tool",
        f"database:{call.id}",
        {
            "call": call.model_dump(mode="json"),
            "scope": [str(binding.tenant_id), str(binding.workspace_id), binding.role],
        },
        lambda: _query_database_live(call, binding, control),
        DatabaseResult | RunToolError,
    )


async def _query_database_live(
    call: ToolCall, binding: RetailBinding, control: ToolControl
) -> DatabaseResult | RunToolError:
    try:
        action = DATABASE_ACTION.validate_python(parse_tool_arguments(call.function.arguments))
        values = None
        relations = []
        offset = None
        if isinstance(action, ListTables):
            query = _TABLES
            offset = action.offset
            values = (offset,)
        elif isinstance(action, DescribeTable):
            query = _COLUMNS
            offset = action.offset
            values = (action.schema_name, action.table, offset)
        else:
            query, relations = parse_read_sql(action.sql)

        async def read(cursor):
            await cursor.execute("SET LOCAL search_path = pg_catalog, core")
            if relations:
                await cursor.execute(_ALLOWED_RELATIONS, (relations, relations))
                allowed = {name for row in await cursor.fetchall() for name in row if name}
                if not set(relations) <= allowed:
                    raise SqlRejected()
            control.require_running()
            if (
                control.phase_deadline is not None
                and asyncio.get_running_loop().time() >= control.phase_deadline
            ):
                raise TimeoutError
            # Project bounded text on the server before transporting the preview.
            await cursor.execute(
                "SELECT pg_catalog.left(pg_catalog.row_to_json(result)::text, "
                f"{MAX_RESULT_BYTES + 1}) "
                f"FROM ({query}) AS result LIMIT {MAX_ROWS + 1}",
                values,
            )
            return await cursor.fetchall()

        return _bounded_result(await read_retail(binding, control, read), offset)
    except (ValueError, RecursionError):
        return "invalid_parameters"
    except RetailIdentityMismatch:
        return "retail_unavailable"
    except (TimeoutError, psycopg.errors.QueryCanceled):
        return "retail_query_timeout"
    except psycopg.Error:
        return "database_query_failed"
