"""受控参数化指标 SQL 执行器（query / compare / drilldown / binding trial）。

核心安全与口径不变量（TECH_DESIGN §3.5 & §4.4）：
1. 执行前逐字节校验 ``sha256(sql_body) == target_hash``，防止 SQL 模板被篡改；
2. 业务参数经绑定 ``param_schema`` 校验，``as_of`` 强制钳制在 ``<= Run 有效截止 K``；
3. 通过 ``read_database`` 复用受管只读连接、真实 ``session_user`` 核验与
   ``SET LOCAL search_path = pg_catalog``；
4. 授权上下文 ``$2::jsonb`` 仅在服务端基于当前数据库会话身份构造，绝不接受模型或用户输入；
5. ``compare`` 按相同 ``as_of`` 与授权分别执行两期并按 ``group_key`` 全量对齐，仅在
   ``additivity == 'additive'`` 且两期均完整时将单侧缺失按 0 求差，其余严格保留 ``None``；
6. 返回正式回执前再次调用 Web ``binding`` 接口复核当前授权与撤销状态，并在 ``access_refs`` 登记
   ``semantic_binding`` 与底层连接引用，确保撤权后历史与报告均不可读。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID, uuid4

from jsonschema import Draft202012Validator

from compass_agent.context_runtime.contracts import AccessRef
from compass_agent.data_connections.connections import DataConnections
from compass_agent.data_connections.transport import (
    AuthorizedDatabaseBinding,
    DatabaseIdentityMismatch,
    read_database,
)
from compass_agent.models.errors import ModelError
from compass_agent.schemas import TenantScope, TrustedContext
from compass_agent.semantic.client import WebSemanticClient
from compass_agent.tools.contracts import ToolControl

MetricOperation = Literal["query", "compare", "drilldown"]


@dataclass(frozen=True, slots=True)
class MetricExecutionReceipt:
    """受控指标查询的权威结构化回执（含来源引用与展示格式化值）。"""

    result_id: str
    operation: MetricOperation
    metric_code: str
    metric_name: str
    asset_id: str
    version_id: str
    version_no: int
    binding_id: str
    binding_hash: str
    manifest_hash: str
    calculation_mode: Literal["metric_query", "trusted_sql"]
    unit: str
    display_unit: str
    additivity: str
    period_start: str
    period_end: str
    timezone: str
    as_of: str
    data_release: str
    rows: list[dict[str, Any]]
    access_refs: tuple[AccessRef, ...]
    comparison_period: dict[str, str] | None = None

    def to_public_dict(self) -> dict[str, Any]:
        columns = (
            [
                "groupLabel",
                "displayValue",
                "previousDisplayValue",
                "deltaDisplayValue",
                "deltaPercent",
                "status",
                "unit",
            ]
            if self.operation == "compare"
            else ["groupLabel", "displayValue", "value", "status", "unit", "dataRelease"]
        )
        payload: dict[str, Any] = {
            "resultId": self.result_id,
            "operation": self.operation,
            "calculationMode": self.calculation_mode,
            "metric": {
                "assetId": self.asset_id,
                "versionId": self.version_id,
                "versionNo": self.version_no,
                "code": self.metric_code,
                "name": self.metric_name,
                "unit": self.unit,
                "displayUnit": self.display_unit,
                "additivity": self.additivity,
            },
            "bindingId": self.binding_id,
            "bindingHash": self.binding_hash,
            "manifestHash": self.manifest_hash,
            "timeRange": {
                "start": self.period_start,
                "end": self.period_end,
                "timezone": self.timezone,
            },
            "asOf": self.as_of,
            "dataRelease": self.data_release,
            "columns": columns,
            "rows": self.rows,
        }
        if self.comparison_period is not None:
            payload["comparisonTimeRange"] = self.comparison_period
        return payload


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _format_display_value(raw: Decimal | None, unit: str, additivity: str) -> str | None:
    """将数据库无损 numeric 按单位换算为面向读者的标准展示串（分->元两位、倍数四位）。"""
    if raw is None:
        return None
    if unit == "cny_cent":
        yuan = (raw / Decimal("100")).quantize(Decimal("0.01"))
        return f"{yuan:,.2f} 元"
    if unit == "ratio" or additivity == "non_additive":
        return f"{raw.quantize(Decimal('0.0001'))}"
    if raw == raw.to_integral_value():
        return f"{int(raw):,}"
    return format(raw.normalize(), "f")


def _to_decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _clamp_as_of(requested: str | None, effective_cutoff: datetime) -> str:
    """校验用户/计划指定的历史可见截止时间不晚于 Run 有效截止 K。"""
    if not requested:
        return effective_cutoff.isoformat()
    try:
        parsed = datetime.fromisoformat(requested.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ModelError("semantic_invalid_parameters", 422) from exc
    if parsed.tzinfo is None:
        raise ModelError("semantic_invalid_parameters", 422)
    cutoff_utc = effective_cutoff.astimezone(UTC)
    if parsed.astimezone(UTC) > cutoff_utc:
        return effective_cutoff.isoformat()
    return parsed.isoformat()


def _bind_psycopg_sql(sql_body: str) -> str:
    """将 PostgreSQL `$1::jsonb / $2::jsonb` 模板安全转换为 psycopg 命名参数（转义字面量 `%`）。"""
    if "$1::jsonb" not in sql_body or "$2::jsonb" not in sql_body:
        raise ModelError("semantic_binding_mismatch", 422)
    escaped = sql_body.replace("%", "%%")
    bound = re.sub(r"\$1::jsonb\b", "%(params)s::jsonb", escaped)
    bound = re.sub(r"\$2::jsonb\b", "%(auth)s::jsonb", bound)
    bound = re.sub(r"\$1\b", "%(params)s", bound)
    bound = re.sub(r"\$2\b", "%(auth)s", bound)
    return bound


async def _can_select_table(cursor: Any, schema_name: str, qualified_table: str) -> bool:
    """检查当前只读数据库身份是否拥有指定模式 USAGE 及目标表 SELECT 权限。"""
    await cursor.execute(
        "SELECT pg_catalog.has_schema_privilege(%s, 'USAGE') "
        "AND pg_catalog.to_regclass(%s) IS NOT NULL",
        (schema_name, qualified_table),
    )
    if not bool((await cursor.fetchone())[0]):
        return False
    await cursor.execute("SELECT pg_catalog.has_table_privilege(%s, 'SELECT')", (qualified_table,))
    return bool((await cursor.fetchone())[0])


async def _inspect_db_auth_scope(
    cursor: Any,
    access_requirements: dict[str, Any],
) -> tuple[dict[str, Any], int | None, tuple[int, ...]]:
    """在当前只读事务内识别真实登录角色的租户、地区、成本权限与数据版本（严格 Fail-Closed）。"""
    default_tid = access_requirements.get("retailTenantId")

    # 1. 按表级权限安全探测最新数据版本，避免受限角色在 SQL 内直查 dataset_release 触发权限拒绝
    data_release = "unknown"
    if await _can_select_table(cursor, "retail_course", "retail_course.dataset_release"):
        await cursor.execute(
            "SELECT release_id FROM retail_course.dataset_release "
            "ORDER BY published_as_of DESC LIMIT 1"
        )
        rel_row = await cursor.fetchone()
        if rel_row and rel_row[0]:
            data_release = str(rel_row[0])

    # 2. 检测当前角色是否可读成本明细表（供 requiresCostPermission 指标门控）
    can_view_cost = await _can_select_table(cursor, "retail_course", "retail_course.cost_entry")

    # 3. 若可直接读取 sec.principal，以真实 session_user 为准读取全租户/区域/成本属性
    if await _can_select_table(cursor, "sec", "sec.principal"):
        await cursor.execute(
            "SELECT tenant_id, all_regions, cost FROM sec.principal "
            "WHERE db_role = session_user LIMIT 1"
        )
        row = await cursor.fetchone()
        if row is not None:
            retail_tid = int(row[0])
            full_tenant = bool(row[1])
            principal_cost = bool(row[2])
            region_ids: tuple[int, ...] = ()
            if not full_tenant and await _can_select_table(cursor, "sec", "sec.principal_region"):
                await cursor.execute(
                    "SELECT region_id FROM sec.principal_region "
                    "WHERE db_role = session_user AND tenant_id = %s ORDER BY region_id",
                    (retail_tid,),
                )
                region_ids = tuple(int(r[0]) for r in await cursor.fetchall())
            if default_tid is not None and int(default_tid) != retail_tid:
                raise ModelError("semantic_access_denied", 403)
            return (
                {
                    "retail_tenant_id": retail_tid,
                    "full_tenant": full_tenant,
                    "allowed_region_ids": None if full_tenant else list(region_ids),
                    "can_view_cost": can_view_cost and principal_cost,
                    "data_release": data_release,
                },
                retail_tid,
                region_ids,
            )

    # 4. 无权读 sec.principal 时，探测 RLS 表并用 sec.allowed 锁定真实租户与全租户权限
    # 注意：sec.allowed(tid, NULL) 判定租户归属，传哨兵 -1 才仅在 all_regions=true 时返回 TRUE
    await cursor.execute(
        "SELECT pg_catalog.to_regprocedure('sec.allowed(smallint,bigint)') IS NOT NULL"
    )
    has_sec_allowed = bool((await cursor.fetchone())[0])

    rls_probes = (
        ("retail_course", "retail_course.channel_product_daily", "region_id"),
        ("retail_course", "retail_course.order_header", "region_id"),
        ("retail_course", "retail_course.geo_area", "geo_id"),
    )
    for schema_name, table_name, region_col in rls_probes:
        if not await _can_select_table(cursor, schema_name, table_name):
            continue
        await cursor.execute(
            f"SELECT DISTINCT tenant_id, {region_col} FROM {table_name} "
            "WHERE tenant_id IS NOT NULL ORDER BY 1, 2 LIMIT 500"
        )
        pairs = await cursor.fetchall()
        if not pairs:
            continue
        tids = sorted({int(p[0]) for p in pairs})
        if has_sec_allowed and len(tids) > 1:
            allowed_tids: list[int] = []
            for cand_tid in tids:
                await cursor.execute(
                    "SELECT sec.allowed(%s::smallint, NULL::bigint)",
                    (cand_tid,),
                )
                if bool((await cursor.fetchone())[0]):
                    allowed_tids.append(cand_tid)
            tids = allowed_tids
        chosen_tid = (
            int(default_tid) if default_tid is not None else (tids[0] if len(tids) == 1 else None)
        )
        if default_tid is not None and len(tids) == 1 and int(default_tid) != tids[0]:
            raise ModelError("semantic_access_denied", 403)
        rids = tuple(
            sorted(
                {
                    int(p[1])
                    for p in pairs
                    if p[1] is not None and (chosen_tid is None or int(p[0]) == chosen_tid)
                }
            )
        )
        full_tenant = False
        if chosen_tid is not None and has_sec_allowed:
            await cursor.execute(
                "SELECT sec.allowed(%s::smallint, -1::bigint)",
                (chosen_tid,),
            )
            full_tenant = bool((await cursor.fetchone())[0])
        return (
            {
                "retail_tenant_id": chosen_tid,
                "full_tenant": full_tenant,
                "allowed_region_ids": None if full_tenant else list(rids),
                "can_view_cost": can_view_cost,
                "data_release": data_release,
            },
            chosen_tid,
            () if full_tenant else rids,
        )

    # 5. 严禁 Fail-Open：无法确认全租户权限时默认 full_tenant=False
    tid = int(default_tid) if default_tid is not None else None
    return (
        {
            "retail_tenant_id": tid,
            "full_tenant": False,
            "allowed_region_ids": [],
            "can_view_cost": can_view_cost,
            "data_release": data_release,
        },
        tid,
        (),
    )


def _select_connection_binding(
    data_connections: DataConnections,
    scope: TenantScope,
    connection_id: str | None,
) -> AuthorizedDatabaseBinding:
    """按绑定指定 connection_id 选取受管只读连接（多连接且未显式指定时 Fail-Closed 拒选）。"""
    bindings = data_connections.bindings_for_run(scope)
    if not bindings:
        raise ModelError("semantic_access_denied", 403)
    if connection_id:
        for item in bindings:
            if str(item.connection_id) == str(connection_id):
                return item
        raise ModelError("semantic_access_denied", 403)
    if len(bindings) != 1:
        raise ModelError("semantic_access_denied", 403)
    return bindings[0]


def _validate_params(params: dict[str, Any], param_schema: dict[str, Any]) -> None:
    """使用绑定声明的 JSON Schema 严格校验业务查询参数。"""
    if not param_schema:
        return
    validator = Draft202012Validator(param_schema)
    errors = sorted(validator.iter_errors(params), key=lambda e: list(e.path))
    if errors:
        raise ModelError("semantic_invalid_parameters", 422)


def _serialize_row(
    raw: dict[str, Any],
    *,
    unit: str,
    additivity: str,
) -> dict[str, Any]:
    val = _to_decimal(raw.get("value"))
    p_start = raw.get("period_start")
    p_end = raw.get("period_end")
    as_of_val = raw.get("as_of")
    return {
        "groupKey": str(raw.get("group_key") or "total"),
        "groupLabel": str(raw.get("group_label") or "总计"),
        "value": None if val is None else format(val, "f"),
        "displayValue": _format_display_value(val, unit, additivity),
        "status": str(raw.get("status") or "OK"),
        "unit": str(raw.get("unit") or unit),
        "periodStart": p_start.isoformat() if isinstance(p_start, date) else str(p_start or ""),
        "periodEnd": p_end.isoformat() if isinstance(p_end, date) else str(p_end or ""),
        "timezone": str(raw.get("timezone") or "Asia/Shanghai"),
        "asOf": as_of_val.isoformat() if isinstance(as_of_val, datetime) else str(as_of_val or ""),
        "dataRelease": str(raw.get("data_release") or ""),
        "meta": raw.get("meta") if isinstance(raw.get("meta"), dict) else {},
    }


class _TransientControl:
    """供无 Run 上下文的试算与单测场景使用的最小 ToolControl 实现。"""

    def __init__(self, run_id: UUID, timeout_s: float = 30.0) -> None:
        from time import monotonic

        self.id: UUID = run_id
        self.deadline_at: float = monotonic() + timeout_s
        self.phase_deadline: float | None = None
        self.cleanup_confirmed: bool = True

    @property
    def stop_reason(self) -> str | None:
        return None

    @property
    def remaining(self) -> float:
        from time import monotonic

        return max(0.1, self.deadline_at - monotonic())

    def require_running(self) -> None:
        return None

    def mark_cleanup_unconfirmed(self) -> None:
        self.cleanup_confirmed = False


async def execute_sql_template(
    *,
    db_binding: AuthorizedDatabaseBinding,
    run_id: UUID,
    sql_body: str,
    target_hash: str,
    param_schema: dict[str, Any],
    access_requirements: dict[str, Any],
    params: dict[str, Any],
    control: ToolControl | None = None,
) -> tuple[list[dict[str, Any]], int | None, tuple[int, ...]]:
    """校验 SQL 摘要与参数 Schema 后，在受管只读连接上执行单次参数化查询。"""
    if _sha256_text(sql_body) != target_hash:
        raise ModelError("semantic_binding_mismatch", 422)
    _validate_params(params, param_schema)
    psycopg_sql = _bind_psycopg_sql(sql_body)
    ctrl: Any = control if control is not None else _TransientControl(run_id)

    captured_tid: int | None = None
    captured_regions: tuple[int, ...] = ()

    async def _work(cursor: Any) -> list[dict[str, Any]]:
        nonlocal captured_tid, captured_regions
        await cursor.execute("SET LOCAL search_path = pg_catalog")
        auth_scope, captured_tid, captured_regions = await _inspect_db_auth_scope(
            cursor, access_requirements
        )
        # 在执行 SQL 前先落位绑定声明的权限门控，避免受限角色碰触无 SELECT 权限的表导致 SQL 异常
        if access_requirements.get("requiresFullTenant"):
            raw_filters = params.get("filters")
            filters_map: dict[str, Any] = raw_filters if isinstance(raw_filters, dict) else {}
            if (
                not auth_scope.get("full_tenant")
                or params.get("group_by") == "region"
                or "region_id" in filters_map
            ):
                return [
                    {
                        "group_key": "total",
                        "group_label": "总计",
                        "value": None,
                        "status": "REGION_SCOPE_REQUIRED_FULL_TENANT",
                        "unit": "ratio",
                        "period_start": params.get("start"),
                        "period_end": params.get("end"),
                        "timezone": params.get("timezone") or "Asia/Shanghai",
                        "as_of": params.get("as_of"),
                        "data_release": auth_scope.get("data_release") or "unknown",
                        "meta": {
                            "reason": (
                                "平台归因指标无地区粒度，仅允许全租户授权执行且不可按地区筛选或下钻"
                            )
                        },
                    }
                ]
        if access_requirements.get("requiresCostPermission") and not auth_scope.get(
            "can_view_cost"
        ):
            raise ModelError("semantic_access_denied", 403)

        await cursor.execute(
            psycopg_sql,
            {"params": json.dumps(params), "auth": json.dumps(auth_scope)},
        )
        cols = [desc.name for desc in (cursor.description or ())]
        fetched = await cursor.fetchall()
        return [dict(zip(cols, row, strict=True)) for row in fetched]

    try:
        rows = await read_database(db_binding, ctrl, _work)
    except DatabaseIdentityMismatch:
        raise ModelError("semantic_access_denied", 403) from None

    return rows, captured_tid, captured_regions


class SemanticMetricExecutor:
    """正式指标工具 `query_metric` 执行器（支持 query / compare / drilldown 与试算）。"""

    def __init__(
        self,
        web_client: WebSemanticClient,
        data_connections: DataConnections,
    ) -> None:
        self._web = web_client
        self._connections = data_connections

    async def execute_plan(
        self,
        *,
        principal: TrustedContext,
        run_id: UUID,
        plan: dict[str, Any],
        operation: MetricOperation = "query",
        comparison: dict[str, str] | None = None,
        drilldown_group: str | None = None,
        parent_group: dict[str, Any] | None = None,
        effective_cutoff: datetime,
        pinned_release_ids: list[str] | None = None,
        control: ToolControl | None = None,
    ) -> MetricExecutionReceipt:
        """按已核准计划执行正式指标计算，并在返回前再次复核绑定与授权。"""
        if principal.scope.kind != "tenant":
            raise ModelError("semantic_access_denied", 403)
        scope = TenantScope(
            kind="tenant",
            tenant_id=principal.scope.tenant_id,
            workspace_id=principal.scope.workspace_id,
        )

        metric = plan["metric"]
        binding_meta = plan["binding"]
        asset_id = str(metric["assetId"])
        version_id = str(metric["versionId"])
        binding_id = str(binding_meta["bindingId"])

        # 1. 执行前向 Web 实时复核指标版本、绑定与撤销状态并获取权威 SQL 正文
        live = await self._web.binding(
            principal,
            asset_id=asset_id,
            version_id=version_id,
            binding_id=binding_id,
            pinned_release_ids=pinned_release_ids,
        )
        live_binding = live["binding"]
        sql_body = str(live_binding["sqlBody"])
        target_hash = str(live_binding["targetHash"])
        if target_hash != str(binding_meta.get("targetHash") or target_hash):
            raise ModelError("semantic_binding_mismatch", 409)

        db_binding = _select_connection_binding(
            self._connections, scope, live_binding.get("connectionId")
        )
        base_params = dict(plan["resolvedParameters"])
        as_of_str = _clamp_as_of(plan.get("historicalAsOf"), effective_cutoff)
        base_params["as_of"] = as_of_str

        # 下钻操作：锁定父分组过滤条件并切换子分组维度（绝不超越父级范围）
        if operation == "drilldown":
            if not drilldown_group:
                raise ModelError("semantic_invalid_parameters", 422)
            allowed_dims = list(metric.get("allowedDimensions") or [])
            if allowed_dims and drilldown_group not in allowed_dims:
                raise ModelError("semantic_invalid_parameters", 422)
            base_params["group_by"] = drilldown_group
            if parent_group:
                merged_filters = dict(base_params.get("filters") or {})
                for k, v in parent_group.items():
                    if k in merged_filters and str(merged_filters[k]) != str(v):
                        # 禁止下钻时擅自放宽或篡改父级已有筛选范围
                        raise ModelError("semantic_access_denied", 403)
                    merged_filters[k] = v
                base_params["filters"] = merged_filters

        unit = str(metric.get("unit") or "")
        definition = metric.get("definition") or {}
        display_unit = str(definition.get("displayUnit") or unit)
        additivity = str(definition.get("additivity") or "additive")
        param_schema = live_binding.get("paramSchema") or {}
        access_reqs = live_binding.get("accessRequirements") or {}

        raw_rows, retail_tid, region_ids = await execute_sql_template(
            db_binding=db_binding,
            run_id=run_id,
            sql_body=sql_body,
            target_hash=target_hash,
            param_schema=param_schema,
            access_requirements=access_reqs,
            params=base_params,
            control=control,
        )
        current_rows = [_serialize_row(r, unit=unit, additivity=additivity) for r in raw_rows]

        # 对比操作：使用同一截止 K 与同一授权独立计算对照期并按 group_key 全量对齐
        comparison_period: dict[str, str] | None = None
        final_rows = current_rows
        if operation == "compare":
            comp = comparison or plan.get("previousEqualWindow")
            if not comp or not comp.get("start") or not comp.get("end"):
                raise ModelError("semantic_invalid_parameters", 422)
            comparison_period = {"start": str(comp["start"]), "end": str(comp["end"])}
            comp_params = {
                **base_params,
                "start": comparison_period["start"],
                "end": comparison_period["end"],
            }
            comp_raw, comp_tid, comp_regions = await execute_sql_template(
                db_binding=db_binding,
                run_id=run_id,
                sql_body=sql_body,
                target_hash=target_hash,
                param_schema=param_schema,
                access_requirements=access_reqs,
                params=comp_params,
                control=control,
            )
            if (comp_tid, comp_regions) != (retail_tid, region_ids):
                # 两期执行期间若底层数据连接权限发生漂移，拒绝生成跨权限范围对比结果
                raise ModelError("semantic_access_denied", 403)
            prev_rows = [_serialize_row(r, unit=unit, additivity=additivity) for r in comp_raw]
            final_rows = _align_comparison_rows(
                current_rows,
                prev_rows,
                unit=unit,
                additivity=additivity,
            )

        # 2. 执行后二次复核 Web 授权（闭合执行期间的撤权窗口，TECH_DESIGN §3.3）
        await self._web.binding(
            principal,
            asset_id=asset_id,
            version_id=version_id,
            binding_id=binding_id,
            pinned_release_ids=pinned_release_ids,
        )

        # 3. 构造统一来源引用（语义绑定引用 + 底层受管连接/区域引用）
        refs: list[AccessRef] = [
            AccessRef(
                tenant_id=str(scope.tenant_id),
                workspace_id=str(scope.workspace_id),
                binding=f"{asset_id}:{version_id}:{binding_id}",
                revision=target_hash[:16],
                kind="semantic_binding",
            ),
            AccessRef(
                tenant_id=str(scope.tenant_id),
                workspace_id=str(scope.workspace_id),
                binding=str(db_binding.connection_id or scope.workspace_id),
                revision=str(db_binding.revision),
                kind=(
                    "retail_region"
                    if region_ids
                    else ("retail_tenant" if retail_tid is not None else "workspace")
                ),
                role=db_binding.role,
                retail_tenant_id=retail_tid,
                region_ids=region_ids,
            ),
        ]

        data_release = next((r["dataRelease"] for r in current_rows if r.get("dataRelease")), "")
        return MetricExecutionReceipt(
            result_id=str(uuid4()),
            operation=operation,
            metric_code=str(metric["code"]),
            metric_name=str(metric["name"]),
            asset_id=asset_id,
            version_id=version_id,
            version_no=int(metric["versionNo"]),
            binding_id=binding_id,
            binding_hash=target_hash,
            manifest_hash=str(plan.get("manifestHash") or ""),
            calculation_mode=(
                "trusted_sql" if live_binding.get("mode") == "trusted_sql" else "metric_query"
            ),
            unit=unit,
            display_unit=display_unit,
            additivity=additivity,
            period_start=str(base_params["start"]),
            period_end=str(base_params["end"]),
            timezone=str(base_params.get("timezone") or "Asia/Shanghai"),
            as_of=as_of_str,
            data_release=data_release,
            rows=final_rows,
            access_refs=tuple(refs),
            comparison_period=comparison_period,
        )

    async def run_trial(
        self,
        *,
        principal: TrustedContext,
        connection_id: str,
        sql_body: str,
        target_hash: str,
        param_schema: dict[str, Any],
        access_requirements: dict[str, Any],
        params: dict[str, Any],
    ) -> dict[str, Any]:
        """响应 Web `/v1/semantic/trial` 试算请求，返回首行汇总实测值与状态供独立预期核对。"""
        if principal.scope.kind != "tenant":
            raise ModelError("semantic_access_denied", 403)
        scope = TenantScope(
            kind="tenant",
            tenant_id=principal.scope.tenant_id,
            workspace_id=principal.scope.workspace_id,
        )
        trial_params = dict(params)
        if not trial_params.get("as_of"):
            trial_params["as_of"] = datetime.now(UTC).isoformat()
        db_binding = _select_connection_binding(self._connections, scope, connection_id)
        rows, _, _ = await execute_sql_template(
            db_binding=db_binding,
            run_id=uuid4(),
            sql_body=sql_body,
            target_hash=target_hash,
            param_schema=param_schema,
            access_requirements=access_requirements,
            params=trial_params,
        )
        first = rows[0] if rows else {}
        val = _to_decimal(first.get("value"))
        return {
            "actualValue": None if val is None else format(val, "f"),
            "actualStatus": str(first.get("status") or "NO_FACTS"),
            "rowCount": len(rows),
            "dataRelease": str(first.get("data_release") or ""),
        }


def _align_comparison_rows(
    current_rows: list[dict[str, Any]],
    prev_rows: list[dict[str, Any]],
    *,
    unit: str,
    additivity: str,
) -> list[dict[str, Any]]:
    """按 groupKey 全量对齐本期与对照期；仅完整可加指标允许单侧缺键按 0 计算有符号差额。"""
    cur_map = {r["groupKey"]: r for r in current_rows}
    prev_map = {r["groupKey"]: r for r in prev_rows}
    all_keys = sorted(set(cur_map) | set(prev_map))
    is_additive = additivity == "additive"

    aligned: list[dict[str, Any]] = []
    for key in all_keys:
        c_row = cur_map.get(key)
        p_row = prev_map.get(key)
        label = (c_row or p_row or {}).get("groupLabel") or key
        c_status = c_row["status"] if c_row else "NO_FACTS"
        p_status = p_row["status"] if p_row else "NO_FACTS"
        c_val = _to_decimal(c_row["value"]) if c_row else None
        p_val = _to_decimal(p_row["value"]) if p_row else None

        can_diff = False
        if c_val is not None and p_val is not None and c_status == "OK" and p_status == "OK":
            can_diff = True
        elif (
            is_additive
            and c_status in {"OK", "NO_FACTS"}
            and p_status in {"OK", "NO_FACTS"}
            and (c_val is not None or p_val is not None)
        ):
            c_val = c_val if c_val is not None else Decimal("0")
            p_val = p_val if p_val is not None else Decimal("0")
            can_diff = True

        delta = (c_val - p_val) if (can_diff and c_val is not None and p_val is not None) else None
        pct: str | None = None
        if delta is not None and p_val is not None and p_val != 0:
            pct = f"{((delta / abs(p_val)) * Decimal('100')).quantize(Decimal('0.01'))}%"

        aligned.append(
            {
                "groupKey": key,
                "groupLabel": label,
                "value": None if c_val is None else format(c_val, "f"),
                "displayValue": _format_display_value(c_val, unit, additivity),
                "previousValue": None if p_val is None else format(p_val, "f"),
                "previousDisplayValue": _format_display_value(p_val, unit, additivity),
                "delta": None if delta is None else format(delta, "f"),
                "deltaDisplayValue": _format_display_value(delta, unit, additivity),
                "deltaPercent": pct,
                "status": "OK" if can_diff else (c_status if c_status != "OK" else p_status),
                "unit": unit,
                "meta": {
                    "currentStatus": c_status,
                    "previousStatus": p_status,
                },
            }
        )
    return aligned
