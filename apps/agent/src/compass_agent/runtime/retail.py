"""唯一固定的 Retail 工具：参数校验、有界只读查询和安全摘要。

模型只能通过 `retail_sales` 访问已授权发布样本。所有 SQL、连接和权限都由
服务端代码与配置决定，模型入参只允许维度、日期、渠道编码等有限字段。
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from typing import Literal
from uuid import UUID

from compass_agent.schemas import TenantScope, ToolCall, TrustedContext
from compass_agent.settings import Settings

from . import retail_sql

# 固定工具名与业务边界；日期区间为上海业务日左闭右开。
TOOL_NAME = "retail_sales"
FIRST_DAY = date(2023, 1, 1)
LAST_DAY = date(2026, 1, 1)
MAX_WINDOW_DAYS = 31
# 多取一行用于检测“超过 200 行”，检测到超限时不返回部分结果。
MAX_ROWS = 201
# 回填给模型的观察结果上限，超出时按整行收缩并标记 truncated。
OBSERVATION_BYTES = 4096
_CHANNEL_CODE = re.compile(r"^[A-Z0-9_]{1,24}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_ROLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


class RetailToolError(Exception):
    """可回传给模型的类型化工具错误；`code` 会进入观察结果而不是数据库。"""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class DateRange:
    """一个左闭右开的业务日期区间。"""

    start: date
    end: date


@dataclass(frozen=True, slots=True)
class RetailParams:
    """已校验的查询参数；数值不会直接拼进 SQL。"""

    dimension: Literal["channel", "product"]
    period: DateRange
    compare: DateRange | None
    channel_code: str | None


@dataclass(frozen=True, slots=True)
class RetailBinding:
    """课堂绑定：Web 租户/空间、零售租户号、发布摘要与受限只读角色。"""

    tenant_id: UUID
    workspace_id: UUID
    retail_tenant_id: int
    release: str
    digest: str
    role: str
    schema: str = "core"


@dataclass(frozen=True, slots=True)
class RetailConfig:
    """Retail 配置结果；全空表示正常但零工具，部分配置记录安全错误。"""

    binding: RetailBinding | None = None
    dsn: str | None = None
    error: str | None = None

    @property
    def enabled(self) -> bool:
        return self.binding is not None and bool(self.dsn) and self.error is None


@dataclass(frozen=True, slots=True)
class RetailRow:
    """渠道或商品的一行聚合结果；金额统一为整数分。"""

    code: str
    name: str
    paid_cent: int
    compare_paid_cent: int | None
    delta_cent: int | None


@dataclass(frozen=True, slots=True)
class RetailQueryResult:
    """一次查询的完整服务端结果；`empty` 与 `error` 必须可区分。"""

    status: Literal["ok", "empty", "error"]
    dimension: Literal["channel", "product"]
    period: DateRange
    compare: DateRange | None
    channel_code: str | None
    rows: tuple[RetailRow, ...] = ()
    total_paid_cent: int = 0
    total_compare_paid_cent: int | None = None
    error_code: str | None = None
    truncated: bool = False

    @property
    def delta_cent(self) -> int | None:
        if self.total_compare_paid_cent is None:
            return None
        return self.total_compare_paid_cent - self.total_paid_cent


@dataclass(frozen=True, slots=True)
class PreparedRetailCall:
    """通过校验、可以进入连接阶段的调用；保留原 tool_call_id。"""

    tool_call_id: str
    params: RetailParams
    binding: RetailBinding


def load_retail_config(settings: Settings) -> RetailConfig:
    """解析并校验课堂绑定；失败只禁用工具，不影响 Agent 启动。"""

    raw = (settings.compass_retail_run_scope or "").strip()
    dsn = settings.compass_retail_run_readonly_dsn.get_secret_value().strip()
    if not raw and not dsn:
        return RetailConfig()
    if not raw or not dsn:
        return RetailConfig(error="retail_config_incomplete")
    try:
        payload = json.loads(raw)
    except ValueError:
        return RetailConfig(error="retail_config_invalid")
    if not isinstance(payload, dict):
        return RetailConfig(error="retail_config_invalid")
    allowed = {
        "tenant_id",
        "workspace_id",
        "retail_tenant_id",
        "release",
        "digest",
        "role",
        "schema",
    }
    required = {"tenant_id", "workspace_id", "retail_tenant_id", "release", "digest", "role"}
    if set(payload) - allowed or not required <= set(payload):
        return RetailConfig(error="retail_config_invalid")
    try:
        retail_tenant_id = int(payload["retail_tenant_id"])
        binding = RetailBinding(
            tenant_id=UUID(str(payload["tenant_id"])),
            workspace_id=UUID(str(payload["workspace_id"])),
            retail_tenant_id=retail_tenant_id,
            release=str(payload["release"]),
            digest=str(payload["digest"]),
            role=str(payload["role"]),
            schema=str(payload.get("schema") or "core"),
        )
    except (ValueError, TypeError, AttributeError):
        return RetailConfig(error="retail_config_invalid")
    if (
        not 1 <= binding.retail_tenant_id <= 32767
        or not binding.release
        or len(binding.release) > 80
        or not _DIGEST.match(binding.digest)
        or not _ROLE.match(binding.role)
        or not _ROLE.match(binding.schema)
    ):
        return RetailConfig(error="retail_config_invalid")
    if not dsn.startswith(("postgresql://", "postgres://")):
        return RetailConfig(error="retail_dsn_invalid")
    return RetailConfig(binding=binding, dsn=dsn)


def parse_date(value: object, field: str) -> date:
    if not isinstance(value, str) or len(value) != 10:
        raise RetailToolError("invalid_arguments", f"{field} 需要 YYYY-MM-DD。")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise RetailToolError("invalid_arguments", f"{field} 不是有效日期。") from exc


def parse_range(value: object, field: str) -> DateRange:
    if not isinstance(value, dict) or set(value) != {"start", "end"}:
        raise RetailToolError("invalid_arguments", f"{field} 需要 start 和 end。")
    start = parse_date(value["start"], field + ".start")
    end = parse_date(value["end"], field + ".end")
    if not FIRST_DAY <= start < end <= LAST_DAY:
        raise RetailToolError("invalid_period", "日期超出允许区间。")
    if not 1 <= (end - start).days <= MAX_WINDOW_DAYS:
        raise RetailToolError("invalid_period", "单段时窗需要 1～31 日。")
    return DateRange(start=start, end=end)


def _decode_arguments(raw: str) -> dict:
    def reject_duplicates(pairs: list[tuple[str, object]]) -> dict:
        result: dict = {}
        for key, value in pairs:
            if key in result:
                raise RetailToolError("invalid_arguments", "参数包含重复字段。")
            result[key] = value
        return result

    try:
        parsed = json.loads(raw or "{}", object_pairs_hook=reject_duplicates)
    except RetailToolError:
        raise
    except ValueError as exc:
        raise RetailToolError("invalid_arguments", "工具参数不是有效 JSON。") from exc
    if not isinstance(parsed, dict):
        raise RetailToolError("invalid_arguments", "工具参数必须是对象。")
    return parsed


def prepare_retail_call(call: ToolCall, binding: RetailBinding | None) -> PreparedRetailCall:
    """在访问数据库前完成工具名、字段、日期和维度校验。"""

    if call.function.name != TOOL_NAME:
        raise RetailToolError("unknown_tool", "只支持 retail_sales 工具。")
    if binding is None:
        raise RetailToolError("tool_unavailable", "当前运行未绑定零售数据源。")
    args = _decode_arguments(call.function.arguments)
    allowed = {"dimension", "period", "compareTo", "channelCode"}
    if set(args) - allowed:
        raise RetailToolError("invalid_arguments", "参数包含未支持字段。")
    dimension = args.get("dimension")
    if dimension not in {"channel", "product"}:
        raise RetailToolError("invalid_dimension", "dimension 只支持 channel 或 product。")
    period = parse_range(args.get("period"), "period")
    compare_raw = args.get("compareTo")
    compare = parse_range(compare_raw, "compareTo") if compare_raw is not None else None
    channel_code = args.get("channelCode")
    if dimension == "product":
        if not isinstance(channel_code, str) or not _CHANNEL_CODE.match(channel_code):
            raise RetailToolError("invalid_channel_code", "商品维度需要合法渠道编码。")
    elif channel_code is not None:
        raise RetailToolError("invalid_channel_code", "渠道维度不接受 channelCode。")
    return PreparedRetailCall(
        tool_call_id=call.id,
        params=RetailParams(
            dimension=dimension,  # type: ignore[arg-type]
            period=period,
            compare=compare,
            channel_code=channel_code,
        ),
        binding=binding,
    )


class RetailService:
    def __init__(
        self,
        config: RetailConfig,
        *,
        query_impl: Callable[[PreparedRetailCall], Awaitable[list[tuple]]] | None = None,
    ) -> None:
        self.config = config
        self._query_impl = query_impl

    def binding_for(self, context: TrustedContext) -> RetailBinding | None:
        """只对精确匹配绑定的租户+工作区返回绑定，浏览器参数无法扩大范围。"""

        binding = self.config.binding
        if binding is None or not self.config.enabled:
            return None
        if not isinstance(context.scope, TenantScope):
            return None
        if (
            context.scope.tenant_id != binding.tenant_id
            or context.scope.workspace_id != binding.workspace_id
        ):
            return None
        return binding

    async def query(self, prepared: PreparedRetailCall, control=None) -> RetailQueryResult:
        """执行一次查询；错误转为类型化结果，取消继续向上传播。"""

        try:
            rows = (
                await self._query_impl(prepared)
                if self._query_impl is not None
                else await self._query_pg(prepared, control)
            )
        except RetailToolError as exc:
            return self._error(prepared, exc.code)
        except asyncio.CancelledError:
            raise
        except Exception:
            return self._error(prepared, "query_failed")
        return self._result(prepared, rows)

    def _error(self, prepared: PreparedRetailCall, code: str) -> RetailQueryResult:
        return RetailQueryResult(
            status="error",
            dimension=prepared.params.dimension,
            period=prepared.params.period,
            compare=prepared.params.compare,
            channel_code=prepared.params.channel_code,
            error_code=code,
        )

    def _result(self, prepared: PreparedRetailCall, rows: list[tuple]) -> RetailQueryResult:
        # 201 行说明真实结果超过 200 行，按超限失败而不是截断交付。
        if len(rows) > MAX_ROWS - 1:
            raise RetailToolError("result_limit", "查询结果超过 200 行。")
        mapped = tuple(
            RetailRow(
                code=str(row[0]),
                name=str(row[1]),
                paid_cent=int(row[2] or 0),
                compare_paid_cent=None if row[3] is None else int(row[3]),
                delta_cent=None if row[3] is None else int(row[3]) - int(row[2] or 0),
            )
            for row in rows
        )
        base_total = sum(row.paid_cent for row in mapped)
        compare_total = (
            sum(row.compare_paid_cent or 0 for row in mapped)
            if prepared.params.compare is not None
            else None
        )
        status: Literal["ok", "empty"] = (
            "empty" if not mapped or base_total + (compare_total or 0) == 0 else "ok"
        )
        return RetailQueryResult(
            status=status,
            dimension=prepared.params.dimension,
            period=prepared.params.period,
            compare=prepared.params.compare,
            channel_code=prepared.params.channel_code,
            rows=mapped,
            total_paid_cent=base_total,
            total_compare_paid_cent=compare_total,
        )

    async def _query_pg(self, prepared: PreparedRetailCall, control=None) -> list[tuple]:
        """用专用只读连接执行固定 SQL；同一事务内先核对身份与 RLS。"""

        from typing import LiteralString, cast

        import psycopg
        from psycopg import sql as pg_sql

        binding = prepared.binding
        params = prepared.params
        compare = params.compare is not None
        starts = [params.period.start]
        ends = [params.period.end]
        if params.compare is not None:
            starts.append(params.compare.start)
            ends.append(params.compare.end)
        values = {
            "tenant_id": binding.retail_tenant_id,
            "range_start": min(starts),
            "range_end": max(ends),
            "base_start": params.period.start,
            "base_end": params.period.end,
            "cmp_start": params.compare.start if params.compare else None,
            "cmp_end": params.compare.end if params.compare else None,
            "channel_code": params.channel_code,
            "table": f"{binding.schema}.channel_product_daily",
        }
        sql = (
            retail_sql.channel_sql(binding.schema, compare=compare)
            if params.dimension == "channel"
            else retail_sql.product_sql(binding.schema, compare=compare)
        )
        conn = None
        try:
            # 每次调用独占连接，换来明确的取消与隔离边界；连接建立最多 3 秒。
            conn = await psycopg.AsyncConnection.connect(self.config.dsn or "", connect_timeout=3)
            async with conn.transaction():
                # 只读事务 + 源端语句时限；身份检查必须在同一事务内完成。
                await conn.execute("SET TRANSACTION READ ONLY")
                await conn.execute("SET LOCAL statement_timeout = '5s'")
                await conn.execute("SET LOCAL idle_in_transaction_session_timeout = '8s'")
                identity = await conn.execute(
                    pg_sql.SQL(cast(LiteralString, retail_sql.identity_sql())),
                    {"table": values["table"]},
                )
                row = await identity.fetchone()
                if row is None:
                    raise RetailToolError("identity_rejected")
                # 实际登录角色、只读状态和事实表 RLS 任一不满足都终止本次调用。
                session_user, current_user, read_only, rls_active = row
                if (
                    str(session_user) != binding.role
                    or str(current_user) != binding.role
                    or str(read_only).lower() not in {"on", "true", "1"}
                    or rls_active is not True
                ):
                    raise RetailToolError("identity_rejected")
                cursor = await conn.execute(pg_sql.SQL(cast(LiteralString, sql)), values)
                return list(await cursor.fetchall())
        except RetailToolError:
            raise
        except asyncio.CancelledError:
            # 终止时先发源端取消，再关闭专用连接；无法确认则交给 Run 进入
            # cleanup_unconfirmed，绝不把状态不明的连接交给后续调用。
            confirmed = await self._cancel_and_close(conn)
            if control is not None:
                control.mark_cleanup(confirmed)
            raise
        except Exception as exc:
            raise RetailToolError("query_failed", type(exc).__name__) from exc
        finally:
            if conn is not None and not conn.closed:
                try:
                    await conn.close()
                except Exception:
                    pass

    async def _cancel_and_close(self, conn) -> bool:
        # 返回 False 表示无法确认源端退出；调用方据此隔离本次连接。
        if conn is None:
            return True
        confirmed = True
        cancel = getattr(conn, "cancel_safe", None)
        if cancel is None:
            return False
        try:
            await asyncio.wait_for(asyncio.shield(cancel()), timeout=1.0)
        except (TimeoutError, asyncio.CancelledError, Exception):
            confirmed = False
        try:
            if not conn.closed:
                await conn.close()
        except Exception:
            confirmed = False
        return confirmed


def observation_payload(result: RetailQueryResult, tool_call_id: str | None = None) -> str:
    payload: dict = {
        "tool": TOOL_NAME,
        "toolCallId": tool_call_id,
        "status": result.status,
        "dimension": result.dimension,
        "unit": "CNY cent",
        "period": {"start": result.period.start.isoformat(), "end": result.period.end.isoformat()},
        "compareTo": (
            None
            if result.compare is None
            else {"start": result.compare.start.isoformat(), "end": result.compare.end.isoformat()}
        ),
        "channelCode": result.channel_code,
        "rowCount": len(result.rows),
        "totalPaidCent": str(result.total_paid_cent),
        "totalComparePaidCent": (
            None if result.total_compare_paid_cent is None else str(result.total_compare_paid_cent)
        ),
        "deltaCent": None if result.delta_cent is None else str(result.delta_cent),
        "errorCode": result.error_code,
    }
    if result.status == "error":
        payload["rows"] = []
    else:
        rows = [
            {
                "code": row.code,
                "name": row.name,
                "paidCent": str(row.paid_cent),
                "comparePaidCent": (
                    None if row.compare_paid_cent is None else str(row.compare_paid_cent)
                ),
                "deltaCent": None if row.delta_cent is None else str(row.delta_cent),
            }
            for row in result.rows[:12]
        ]
        payload["truncated"] = len(result.rows) > 12
        payload["rows"] = rows
    # 按整行收缩直到不超过 4 KiB；宁可少给预览，也不把超长内容塞给模型。
    while True:
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if len(text.encode("utf-8")) <= OBSERVATION_BYTES or not payload.get("rows"):
            return text
        payload["rows"] = payload["rows"][:-1]
        payload["truncated"] = True


def error_observation(code: str) -> str:
    return json.dumps(
        {"tool": TOOL_NAME, "status": "error", "errorCode": code},
        ensure_ascii=False,
        separators=(",", ":"),
    )


def safe_summary(result: RetailQueryResult) -> str:
    if result.status == "error":
        return f"零售查询未完成（{result.error_code or 'query_failed'}）。"
    if result.dimension == "channel":
        label = "渠道汇总"
    else:
        label = f"商品拆分 {result.channel_code}" if result.channel_code else "商品拆分"
    scope = (
        f"{result.period.start.isoformat()} 至 {result.period.end.isoformat()}"
        if result.compare is None
        else (
            f"{result.period.start.isoformat()} 至 {result.period.end.isoformat()}，对比 "
            f"{result.compare.start.isoformat()} 至 {result.compare.end.isoformat()}"
        )
    )
    if result.status == "empty":
        return f"{label}：{scope} 无实付记录。"
    total = result.total_paid_cent / 100
    text = f"{label}：{scope}，{len(result.rows)} 组，实付合计 {total:,.2f} 元"
    if result.total_compare_paid_cent is not None:
        delta = (result.total_compare_paid_cent - result.total_paid_cent) / 100
        text += f"，较基准段变化 {delta:,.2f} 元"
    return text


__all__ = [
    "DateRange",
    "PreparedRetailCall",
    "RetailBinding",
    "RetailConfig",
    "RetailParams",
    "RetailQueryResult",
    "RetailRow",
    "RetailService",
    "RetailToolError",
    "error_observation",
    "load_retail_config",
    "observation_payload",
    "prepare_retail_call",
    "safe_summary",
]
