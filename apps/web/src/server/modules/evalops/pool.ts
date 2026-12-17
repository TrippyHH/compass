import { z } from "zod";
import type { EvalPool, EvalCase } from "../../../contracts/evalops";
import { allowed, scopeArgs, type Available, type Scope } from "./visibility.ts";
import { dimensions } from "../../../contracts/evalops-query";
import type { SqlClient } from "../../platform/db";
import { reject } from "../../platform/errors";
import { validateCase } from "./case";
import { columns, poolPredicate } from "./filters";
import { sourceRow } from "./sources";

const pageSize = 12;
const request = z.strictObject({
  kind: z.literal("run"),
  page: z
    .string()
    .regex(/^[1-9]\d{0,8}$/)
    .default("1"),
  q: z.string().max(256).default(""),
  filters: z.string().max(8192).default("{}"),
});

// Only placeholders $1–$4 belong to the fixed query. Bind all user values after them.
export function parsePoolQuery(params: Record<string, string>) {
  const { page, q, filters } = request.parse(params);
  let parsed: unknown;
  try {
    parsed = JSON.parse(filters);
  } catch {
    reject("validation_failed");
  }
  if (
    !parsed ||
    typeof parsed !== "object" ||
    Array.isArray(parsed) ||
    Object.hasOwn(parsed, "__proto__")
  )
    reject("validation_failed");
  const picks = z.record(z.string(), z.string().min(1).max(256)).parse(parsed);
  const args: unknown[] = [null, null, null, Number(page)];
  const predicate = poolPredicate(q, picks, args);
  return { page: Number(page), predicate, values: args.slice(4) };
}

type Bucket = { key: string; value: string; count: number };
type QueryRow = {
  available: number;
  total: number;
  page: number;
  records: EvalCase[];
  options: EvalPool["options"];
  buckets: Bucket[];
};

// Only registered dimensions supply SQL identifiers. All user inputs stay bound.
// Separate lateral branches count each case once per value without multiplying arrays.
const scalars = dimensions
  .filter((d) => !d.multiple)
  .map(({ key, path }) => `('${key}',s.${columns[key]}::text,'/${path}')`)
  .join(",");
const arrays = dimensions
  .filter((d) => d.multiple && !d.perMetric)
  .map(({ key, path }) => `('${key}','${path.split("/")[1]}')`)
  .join(",");
const metrics = dimensions
  .filter((d) => d.perMetric)
  .map(({ key }) => `('${key}')`)
  .join(",");

const distributions = (perMetric: string) => `
  SELECT d.key,d.value,count(DISTINCT s.case_id)::int AS count
  FROM matched s
  CROSS JOIN LATERAL (
    SELECT k, coalesce(v, CASE WHEN s.missing ->> path = 'not_applicable' THEN '不适用' ELSE '未知' END)
    FROM (VALUES ${scalars}) scalar(k,v,path)
    UNION ALL
    SELECT k, CASE WHEN s.missing ->> ('/features/' || field) = 'not_applicable' THEN '不适用'
                   WHEN s.features ->> field IS NULL THEN '未知'
                   WHEN item IS NULL THEN '无'
                   WHEN k='dept' THEN item ->> 'name' ELSE item #>> '{}' END
    FROM (VALUES ${arrays}) fields(k,field)
    LEFT JOIN LATERAL jsonb_array_elements(NULLIF(s.features -> field,'null'::jsonb)) a(item) ON true
    UNION ALL
    SELECT k, coalesce(m.item ->> k,
      CASE WHEN (m.item IS NULL AND s.involves_metric IS FALSE) OR
        s.missing ->> ('/features/metric_checks/' || (n-1)::text || '/' || k)='not_applicable'
        THEN '不适用' ELSE '未知' END)
    FROM (VALUES ${metrics}) checks(k)
    LEFT JOIN LATERAL jsonb_array_elements(NULLIF(s.features -> 'metric_checks','null'::jsonb))
      WITH ORDINALITY AS m(item,n) ON ${perMetric}
  ) AS d(key,value)
  GROUP BY d.key,d.value`;

// Dynamic options cover the authorized pool, independent of current filters and page.
const options = `
  SELECT key,array_agg(DISTINCT value ORDER BY value) AS choices
  FROM allowed a
  JOIN web.evalops_case c USING(case_id)
  CROSS JOIN LATERAL (
    SELECT 'scene',c.scene_id
    UNION ALL
    SELECT 'dept',d ->> 'name' FROM jsonb_array_elements(NULLIF(c.payload #> '{features,departments}','null'::jsonb)) d
    UNION ALL
    SELECT 'skill',coalesce(s ->> 'name',s ->> 'id') FROM jsonb_array_elements(NULLIF(c.payload #> '{features,skills}','null'::jsonb)) s
  ) AS o(key,value)
  WHERE value IS NOT NULL
  GROUP BY key`;

const optionLists = `coalesce((SELECT jsonb_object_agg(key,choices) FROM (${options}) o), '{}'::jsonb)`;
function normalizeOptions(options: Partial<EvalPool["options"]>): EvalPool["options"] {
  return { dept: options.dept ?? [], skill: options.skill ?? [], scene: options.scene ?? [] };
}

// The dictionary reuses the same authorized pool without selecting questions or running breakdowns.
export async function readOptions(db: SqlClient, scope: Scope, current: Map<string, Available>) {
  const {
    rows: [row],
  } = await db.query<Pick<QueryRow, "options">>(
    `WITH ${allowed} SELECT ${optionLists} AS options`,
    scopeArgs(scope, current),
  );
  return normalizeOptions(row.options);
}

// A single SQL snapshot supplies options, counts, distributions and the requested 12 records.
// SQL expressions are fixed by the registry and server predicates.
export async function readPool(
  db: SqlClient,
  scope: Scope,
  query: ReturnType<typeof parsePoolQuery>,
  current: Map<string, Available>,
): Promise<Omit<EvalPool, "timeZone">> {
  const {
    rows: [data],
  } = await db.query<QueryRow>(
    `
    WITH ${allowed}, matched AS MATERIALIZED (
      SELECT c.case_id,c.created_at,c.outcome_status,c.scene_id,c.first_business_action,c.board_published,
             c.input_mode,c.skill_selection,c.involves_metric,c.mentions_metric,c.specifies_definition,
             c.payload -> 'features' AS features,c.payload -> 'missing' AS missing
      FROM web.evalops_case c JOIN allowed USING(case_id)
      WHERE c.tenant_id=$1 AND c.workspace_id=$2 AND c.source_kind='run' AND (${query.predicate.where})
    ), totals AS (
      SELECT count(*)::int AS total, least($4::int, greatest(1,ceil(count(*) / ${pageSize}.0)::int)) AS page
      FROM matched
    ), selected AS (
      SELECT case_id FROM matched ORDER BY created_at DESC,case_id
      LIMIT ${pageSize} OFFSET (SELECT (page-1)*${pageSize} FROM totals)
    )
    SELECT totals.*, (SELECT count(*)::int FROM allowed) AS available,
      coalesce((SELECT jsonb_agg(c.payload ORDER BY c.created_at DESC,c.case_id)
                FROM selected JOIN web.evalops_case c USING(case_id)), '[]'::jsonb) AS records,
      ${optionLists} AS options,
      coalesce((SELECT jsonb_agg(b) FROM (${distributions(query.predicate.target)}) b), '[]'::jsonb) AS buckets
    FROM totals`,
    [...scopeArgs(scope, current), query.page, ...query.values],
  );
  const items = data.records.map((item) => {
    const row = sourceRow(validateCase(item), current.get(item.source_ref.task_id));
    if (!row.record) reject("unavailable");
    return row;
  });
  return {
    items,
    page: data.page,
    pageSize,
    total: data.total,
    available: data.available,
    options: normalizeOptions(data.options),
    distributions: dimensions.map(({ key, title, options }) => ({
      key,
      title,
      buckets: data.buckets
        .filter((b) => b.key === key)
        .map(({ value, count }) => ({
          label: options.find((item) => item.value === value)?.label ?? value,
          count,
          percent: (100 * count) / data.total,
        }))
        .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label, "zh-CN")),
    })),
  };
}
