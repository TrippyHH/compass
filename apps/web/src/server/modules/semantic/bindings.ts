import "server-only";
import { randomUUID } from "node:crypto";
import type { SqlClient } from "../../platform/db";
import { ApplicationError } from "../../platform/errors";
import type { ExecutionBindingMode, SemanticActorContext } from "./types";
import { isSafeSqlIdentifier, isSafeTableName, sha256Hex } from "./types";
import { checkOrStoreIdempotentEvent } from "./catalog";

/** 受控聚合绑定编译输入（仅支持白名单表列与安全聚合原语，严禁自由 SQL 拼接）。 */
export type AggregateCompileSpec = {
  table: string;
  measureColumn: string;
  aggregation: "sum" | "count" | "count_distinct" | "min" | "max" | "avg";
  timeColumn: string;
  visibleTimeColumn?: string;
  tenantColumn?: string;
  unit: string;
  timezone?: string;
  dimensions?: readonly { key: string; column: string; labelColumn?: string }[];
  filterColumns?: readonly { key: string; column: string }[];
  staticWhere?: readonly { column: string; op: "=" | "<>" | "IN"; value: string | readonly string[] }[];
};

/**
 * 确定性受控聚合编译器（TECH_DESIGN §3.5）：
 * 校验表名、列名、聚合函数与过滤项均满足严格标识符白名单，生成统一 `$1::jsonb / $2::jsonb` 契约 SQL。
 */
export function compileAggregateBinding(spec: AggregateCompileSpec): {
  sqlBody: string;
  targetHash: string;
  paramSchema: Record<string, unknown>;
  resultSchema: Record<string, unknown>;
} {
  if (!isSafeTableName(spec.table)) {
    throw new ApplicationError("validation_failed", `表名 ${spec.table} 不符合 schema.table 安全格式。`);
  }
  if (!isSafeSqlIdentifier(spec.measureColumn) || !isSafeSqlIdentifier(spec.timeColumn)) {
    throw new ApplicationError("validation_failed", "度量列或时间列标识符不合法。");
  }
  const visibleCol = spec.visibleTimeColumn || "available_at";
  if (!isSafeSqlIdentifier(visibleCol)) {
    throw new ApplicationError("validation_failed", "可见时间列标识符不合法。");
  }
  const tenantCol = spec.tenantColumn || "tenant_id";
  if (!isSafeSqlIdentifier(tenantCol)) {
    throw new ApplicationError("validation_failed", "租户列标识符不合法。");
  }

  const dims = spec.dimensions || [];
  for (const d of dims) {
    if (!isSafeSqlIdentifier(d.key) || !isSafeSqlIdentifier(d.column)) {
      throw new ApplicationError("validation_failed", `维度定义 ${d.key} 含非法标识符。`);
    }
    if (d.labelColumn && !isSafeSqlIdentifier(d.labelColumn)) {
      throw new ApplicationError("validation_failed", `维度展示列 ${d.labelColumn} 含非法标识符。`);
    }
  }
  const filterCols = spec.filterColumns || [];
  for (const f of filterCols) {
    if (!isSafeSqlIdentifier(f.key) || !isSafeSqlIdentifier(f.column)) {
      throw new ApplicationError("validation_failed", `筛选字段 ${f.key} 含非法标识符。`);
    }
  }

  const aggExpr =
    spec.aggregation === "count_distinct"
      ? `COUNT(DISTINCT t.${spec.measureColumn})::numeric`
      : `${spec.aggregation.toUpperCase()}(t.${spec.measureColumn})::numeric`;

  const dimKeyCases = [
    `WHEN 'day' THEN to_char((t.${spec.timeColumn} AT TIME ZONE c.tz)::date, 'YYYY-MM-DD')`,
    ...dims.map((d) => `WHEN '${d.key}' THEN COALESCE(t.${d.column}::text, 'unassigned')`),
  ].join("\n      ");
  const dimLabelCases = [
    `WHEN 'day' THEN to_char((t.${spec.timeColumn} AT TIME ZONE c.tz)::date, 'YYYY-MM-DD')`,
    ...dims.map(
      (d) =>
        `WHEN '${d.key}' THEN COALESCE(t.${d.labelColumn || d.column}::text, '未归属')`,
    ),
  ].join("\n      ");

  const filterClauses = filterCols
    .map(
      (f) =>
        `AND (NOT (c.f ? '${f.key}') OR t.${f.column}::text = ANY (SELECT elem FROM jsonb_array_elements_text(CASE WHEN jsonb_typeof(c.f->'${f.key}') = 'array' THEN c.f->'${f.key}' ELSE jsonb_build_array(c.f->'${f.key}') END) elem))`,
    )
    .join("\n    ");

  const staticClauses = (spec.staticWhere || [])
    .map((cond) => {
      if (!isSafeSqlIdentifier(cond.column)) {
        throw new ApplicationError("validation_failed", `固定条件列 ${cond.column} 不合法。`);
      }
      if (cond.op === "IN") {
        if (!Array.isArray(cond.value) || cond.value.length === 0) {
          throw new ApplicationError("validation_failed", `固定条件 ${cond.column} 的 IN 列表不能为空。`);
        }
        const lits = cond.value.map((v) => `'${String(v).replaceAll("'", "''")}'`).join(", ");
        return `AND t.${cond.column} IN (${lits})`;
      }
      const lit = `'${String(cond.value).replaceAll("'", "''")}'`;
      return `AND t.${cond.column} ${cond.op} ${lit}`;
    })
    .join("\n    ");

  const tzDefault = (spec.timezone || "Asia/Shanghai").replaceAll("'", "''");
  const unitLit = spec.unit.replaceAll("'", "''");

  const sqlBody = `-- 受控聚合编译器生成：${spec.table} (${spec.aggregation}(${spec.measureColumn}))
WITH _in AS (
  SELECT $1::jsonb AS p, $2::jsonb AS a
),
_cfg AS (
  SELECT
    (p->>'start')::date AS d_start,
    (p->>'end')::date AS d_end,
    COALESCE(NULLIF(p->>'timezone', ''), '${tzDefault}') AS tz,
    (p->>'as_of')::timestamptz AS k_at,
    COALESCE(NULLIF(p->>'group_by', ''), 'total') AS grp,
    COALESCE(p->'filters', '{}'::jsonb) AS f,
    (a->>'retail_tenant_id')::smallint AS tid,
    (((p->>'start')::date::timestamp) AT TIME ZONE COALESCE(NULLIF(p->>'timezone', ''), '${tzDefault}')) AS ts_start,
    (((p->>'end')::date::timestamp) AT TIME ZONE COALESCE(NULLIF(p->>'timezone', ''), '${tzDefault}')) AS ts_end
  FROM _in
),
_agg AS (
  SELECT
    CASE c.grp
      ${dimKeyCases}
      ELSE 'total'
    END AS group_key,
    CASE c.grp
      ${dimLabelCases}
      ELSE '总计'
    END AS group_label,
    ${aggExpr} AS val,
    COUNT(*)::bigint AS row_count
  FROM ${spec.table} t
  CROSS JOIN _cfg c
  WHERE c.tid IS NOT NULL
    AND t.${tenantCol} = c.tid
    AND t.${spec.timeColumn} >= c.ts_start
    AND t.${spec.timeColumn} < c.ts_end
    AND t.${visibleCol} <= c.k_at
    ${staticClauses}
    ${filterClauses}
  GROUP BY 1, 2
)
SELECT
  a.group_key,
  a.group_label,
  a.val AS value,
  'OK'::text AS status,
  '${unitLit}'::text AS unit,
  c.d_start AS period_start,
  c.d_end AS period_end,
  c.tz AS timezone,
  c.k_at AS as_of,
  'compiled'::text AS data_release,
  jsonb_build_object('row_count', a.row_count, 'compiled_mode', 'aggregate') AS meta
FROM _agg a CROSS JOIN _cfg c
UNION ALL
SELECT
  'total'::text,
  '总计'::text,
  CASE WHEN c.grp = 'total' THEN 0::numeric ELSE NULL::numeric END,
  CASE WHEN c.grp = 'total' THEN 'OK'::text ELSE 'NO_FACTS'::text END,
  '${unitLit}'::text,
  c.d_start,
  c.d_end,
  c.tz,
  c.k_at,
  'compiled'::text,
  jsonb_build_object('row_count', 0, 'compiled_mode', 'aggregate')
FROM _cfg c
WHERE NOT EXISTS (SELECT 1 FROM _agg)
ORDER BY 1;`;

  const allowedDimensions = ["total", "day", ...dims.map((d) => d.key)];
  const paramSchema = {
    type: "object",
    required: ["start", "end", "as_of"],
    additionalProperties: false,
    properties: {
      start: { type: "string", format: "date" },
      end: { type: "string", format: "date" },
      as_of: { type: "string", format: "date-time" },
      timezone: { type: "string", default: spec.timezone || "Asia/Shanghai" },
      group_by: { type: "string", enum: allowedDimensions, default: "total" },
      filters: {
        type: "object",
        additionalProperties: false,
        properties: Object.fromEntries(
          filterCols.map((f) => [
            f.key,
            {
              oneOf: [
                { type: "string" },
                { type: "integer" },
                { type: "array", items: { type: ["string", "integer"] }, minItems: 1, maxItems: 100 },
              ],
            },
          ]),
        ),
      },
    },
  };
  const resultSchema = {
    type: "object",
    required: [
      "group_key",
      "group_label",
      "value",
      "status",
      "unit",
      "period_start",
      "period_end",
      "timezone",
      "as_of",
      "data_release",
      "meta",
    ],
    properties: {
      group_key: { type: "string" },
      group_label: { type: "string" },
      value: { type: ["string", "number", "null"] },
      status: { type: "string" },
      unit: { type: "string", const: spec.unit },
    },
  };

  return { sqlBody, targetHash: sha256Hex(sqlBody), paramSchema, resultSchema };
}

/**
 * 为指定指标版本登记或更新本工作区本地执行绑定。
 * 模板、连接或参数契约变更会生成新的 target_hash 并自动重置为 candidate，强制重新试算与双审。
 */
export async function upsertExecutionBinding(
  client: SqlClient,
  actor: SemanticActorContext,
  input: {
    requestKey: string;
    bindingId?: string;
    versionId: string;
    mode: ExecutionBindingMode;
    connectionId: string | null;
    sourceLocator?: string;
    sqlBody?: string;
    compileSpec?: AggregateCompileSpec;
    paramSchema?: Record<string, unknown>;
    resultSchema?: Record<string, unknown>;
    accessRequirements?: Record<string, unknown>;
  },
) {
  if (actor.tenantRole !== "admin" && !actor.permissions.has("semantics.manage")) {
    throw new ApplicationError("forbidden", "需要语义管理权限方可配置工作区执行绑定。");
  }
  return checkOrStoreIdempotentEvent(
    client,
    actor,
    input.requestKey,
    "binding.upsert",
    input,
    async () => {
      // 校验目标指标版本存在且归属当前租户或平台公共定义
      const ver = await client.query<{
        version_id: string;
        kind: string;
        tenant_id: string | null;
      }>(
        `SELECT v.version_id, a.kind, os.tenant_id
         FROM web.semantic_versions v
         JOIN web.semantic_assets a ON a.asset_id = v.asset_id
         JOIN web.semantic_scopes os ON os.scope_id = a.owner_scope_id
         WHERE v.version_id = $1`,
        [input.versionId],
      );
      if (!ver.rows[0] || ver.rows[0].kind !== "metric") {
        throw new ApplicationError("not_found", "目标指标版本不存在。");
      }
      if (ver.rows[0].tenant_id && ver.rows[0].tenant_id !== actor.tenantId) {
        throw new ApplicationError("not_found", "目标指标版本不存在。");
      }

      let sqlBody = input.sqlBody || "";
      let targetHash = "";
      let paramSchema = input.paramSchema || {};
      let resultSchema = input.resultSchema || {};

      if (input.mode === "aggregate" && input.compileSpec) {
        const compiled = compileAggregateBinding(input.compileSpec);
        sqlBody = compiled.sqlBody;
        targetHash = compiled.targetHash;
        paramSchema = compiled.paramSchema;
        resultSchema = compiled.resultSchema;
      } else {
        if (!sqlBody.trim()) {
          throw new ApplicationError("validation_failed", "trusted_sql / view 绑定必须提供非空 SQL 模板。");
        }
        targetHash = sha256Hex(sqlBody);
      }

      if (input.bindingId) {
        const existing = await client.query<{
          binding_id: string;
          workspace_id: string;
          version_id: string;
        }>(
          "SELECT binding_id, workspace_id, version_id FROM web.execution_bindings WHERE binding_id = $1 FOR UPDATE",
          [input.bindingId],
        );
        if (
          !existing.rows[0] ||
          existing.rows[0].workspace_id !== actor.workspaceId ||
          existing.rows[0].version_id !== input.versionId
        ) {
          throw new ApplicationError("not_found", "当前工作区不存在与该指标版本匹配的执行绑定。");
        }
        // 更新绑定内容或连接后强制清空试算回执并重置为 candidate，使历史审批自动失效
        await client.query(
          `UPDATE web.execution_bindings
           SET mode = $2, connection_id = $3, source_locator = $4, sql_body = $5, target_hash = $6,
               param_schema = $7::jsonb, result_schema = $8::jsonb, access_requirements = $9::jsonb,
               status = 'candidate', trial_receipt = NULL, updated_at = now()
           WHERE binding_id = $1`,
          [
            input.bindingId,
            input.mode,
            input.connectionId,
            input.sourceLocator || "",
            sqlBody,
            targetHash,
            JSON.stringify(paramSchema),
            JSON.stringify(resultSchema),
            JSON.stringify(input.accessRequirements || {}),
          ],
        );
        return { bindingId: input.bindingId, targetHash, status: "candidate" };
      }

      const bindingId = randomUUID();
      await client.query(
        `INSERT INTO web.execution_bindings
          (binding_id, version_id, tenant_id, workspace_id, mode, connection_id, source_locator,
           sql_body, target_hash, param_schema, result_schema, access_requirements, status, created_by)
         VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10::jsonb,$11::jsonb,$12::jsonb,'candidate',$13)`,
        [
          bindingId,
          input.versionId,
          actor.tenantId,
          actor.workspaceId,
          input.mode,
          input.connectionId,
          input.sourceLocator || "",
          sqlBody,
          targetHash,
          JSON.stringify(paramSchema),
          JSON.stringify(resultSchema),
          JSON.stringify(input.accessRequirements || {}),
          actor.userId,
        ],
      );
      return { bindingId, targetHash, status: "candidate" };
    },
  );
}

/**
 * 登记工作区绑定的独立预期试算回执（供数据审批前置核对；支持传入 Agent 试算回调或测试桩）。
 */
export async function recordBindingTrial(
  client: SqlClient,
  actor: SemanticActorContext,
  bindingId: string,
  input: {
    expectedTargetHash?: string;
    params: Record<string, unknown>;
    expectedValue: string | number;
    tolerance?: number;
    actualValue: string | number | null;
    actualStatus: string;
    rowCount: number;
    dataRelease?: string;
  },
) {
  if (actor.tenantRole !== "admin" && !actor.permissions.has("semantics.manage") && !actor.permissions.has("semantics.approve")) {
    throw new ApplicationError("forbidden", "当前身份无权执行绑定试算校验。");
  }
  const row = (
    await client.query<{
      binding_id: string;
      workspace_id: string;
      connection_id: string | null;
      target_hash: string;
      status: string;
    }>(
      "SELECT binding_id, workspace_id, connection_id, target_hash, status FROM web.execution_bindings WHERE binding_id = $1 FOR UPDATE",
      [bindingId],
    )
  ).rows[0];
  if (!row || row.workspace_id !== actor.workspaceId) {
    throw new ApplicationError("not_found", "当前工作区不存在该执行绑定。");
  }
  if (input.expectedTargetHash && input.expectedTargetHash !== row.target_hash) {
    throw new ApplicationError("conflict", "执行绑定模板已更新，请刷新后重新试算。");
  }
  if (!row.connection_id) {
    throw new ApplicationError("validation_failed", "执行绑定尚未关联受管只读数据连接，无法通过试算。");
  }

  const tol = input.tolerance ?? 0.0001;
  const expectedNum = Number(input.expectedValue);
  const actualNum = input.actualValue === null ? Number.NaN : Number(input.actualValue);
  const matched =
    input.actualStatus === "OK" &&
    Number.isFinite(expectedNum) &&
    Number.isFinite(actualNum) &&
    Math.abs(actualNum - expectedNum) <= tol;

  const receipt = {
    passed: matched,
    targetHash: row.target_hash,
    connectionId: row.connection_id,
    params: input.params,
    expectedValue: String(input.expectedValue),
    actualValue: input.actualValue === null ? null : String(input.actualValue),
    actualStatus: input.actualStatus,
    rowCount: input.rowCount,
    dataRelease: input.dataRelease || "",
    verifiedBy: actor.userId,
    verifiedAt: new Date().toISOString(),
  };

  if (!matched) {
    await client.query(
      "UPDATE web.execution_bindings SET status = 'candidate', trial_receipt = $2::jsonb, updated_at = now() WHERE binding_id = $1",
      [bindingId, JSON.stringify(receipt)],
    );
    throw new ApplicationError(
      "validation_failed",
      `试算结果与预期不符：预期 ${input.expectedValue}，实测 ${input.actualValue ?? "NULL"}（状态 ${input.actualStatus}）。`,
    );
  }

  await client.query(
    "UPDATE web.execution_bindings SET status = 'trial_passed', trial_receipt = $2::jsonb, updated_at = now() WHERE binding_id = $1",
    [bindingId, JSON.stringify(receipt)],
  );
  return { bindingId, status: "trial_passed", trialReceipt: receipt };
}

/** 读取本工作区指定执行绑定详情（严格限制跨工作区不可见，返回 404）。 */
export async function getWorkspaceBinding(
  client: SqlClient,
  actor: SemanticActorContext,
  bindingId: string,
  requirePublished = false,
) {
  const row = (
    await client.query<{
      binding_id: string;
      version_id: string;
      tenant_id: string;
      workspace_id: string;
      mode: ExecutionBindingMode;
      connection_id: string | null;
      source_locator: string;
      sql_body: string;
      target_hash: string;
      param_schema: Record<string, unknown>;
      result_schema: Record<string, unknown>;
      access_requirements: Record<string, unknown>;
      status: string;
      trial_receipt: Record<string, unknown> | null;
      created_by: string;
    }>("SELECT * FROM web.execution_bindings WHERE binding_id = $1", [bindingId])
  ).rows[0];

  if (!row || row.tenant_id !== actor.tenantId || row.workspace_id !== actor.workspaceId) {
    throw new ApplicationError("not_found", "当前工作区不存在该执行绑定。");
  }

  const revoked = await client.query<{ revocation_id: string }>(
    "SELECT revocation_id FROM web.semantic_revocation WHERE target_kind = 'binding' AND target_id = $1 LIMIT 1",
    [bindingId],
  );
  if (revoked.rows.length > 0 || row.status === "revoked") {
    throw new ApplicationError("forbidden", "该执行绑定已被撤销，无法继续计算。");
  }
  if (requirePublished && row.status !== "published") {
    throw new ApplicationError("forbidden", "该执行绑定尚未发布生效。");
  }
  return row;
}
