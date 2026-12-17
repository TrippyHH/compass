import { byKey, groups, countBuckets } from "../../../contracts/evalops-query.ts";
import { reject } from "../../platform/errors.ts";

type Bind = (value: string | boolean) => string;
const options = new Map(
  groups()
    .flat()
    .map((f) => [f.key, f.options]),
);
export const columns: Record<string, string> = {
  mode: "input_mode",
  skillSource: "skill_selection",
  related: "involves_metric",
  mention: "mentions_metric",
  specified: "specifies_definition",
  status: "outcome_status",
  action: "first_business_action",
  scene: "scene_id",
  published: "board_published",
};
// 以下路径均来自字典。SQL NULL 包括 JSON null，缺失原因按快照中的 JSON Pointer 读取。
const valueAt = (path: string) => `(c.payload #>> '{${path.replaceAll("/", ",")}}')`;
const reasonAt = (path: string) => `(c.payload -> 'missing' ->> '/${path}')`;
const checks = "NULLIF(c.payload #> '{features,metric_checks}', 'null'::jsonb)";
const targets = `jsonb_array_elements(${checks}) WITH ORDINALITY AS m(item, n)`;
const metricReason = (key: string, missing = "c.payload -> 'missing'") =>
  `(${missing} ->> ('/features/metric_checks/' || (m.n - 1)::text || '/${key}'))`;
const unknown = (sql: string, reason: string) =>
  `(${sql} IS NULL AND ${reason} IS DISTINCT FROM 'not_applicable')`;

// 与详情的 incomplete() 共用缺项口径，逐指标检查只看指标存在性与可执行性。
function incomplete() {
  const terms = ["dept", "uses", "mode", "skillSource", "mention"].map((key) => {
    const { path } = byKey.get(key)!;
    return unknown(columns[key] ? `c.${columns[key]}` : valueAt(path), reasonAt(path));
  });
  terms.push(unknown(valueAt("features/scenario_source"), reasonAt("features/scenario_source")));
  const gaps = ["metric_exists", "executable"].map((key) =>
    unknown(`(m.item ->> '${key}')`, metricReason(key)),
  );
  terms.push(`EXISTS (SELECT 1 FROM ${targets} WHERE ${gaps.join(" OR ")})`);
  return `(${terms.join(" OR ")})`;
}

function storedValue(key: string, label: string) {
  const feature = byKey.get(key);
  const option = feature?.options.find((item) => item.label === label);
  if (!option) reject("validation_failed");
  return feature?.boolean ? option.value === "true" : option.value;
}

function field(key: string, value: string, bind: Bind) {
  if (key === "quality") return value === "有缺项" ? incomplete() : `NOT ${incomplete()}`;
  const feature = byKey.get(key);
  if (!feature) reject("validation_failed");
  const { path } = feature;
  const column = columns[key] && `c.${columns[key]}`;
  const sql = column ?? valueAt(path);
  const [group, name] = path.split("/");
  const contains = (item: unknown) =>
    `c.payload @> ${bind(JSON.stringify({ [group]: { [name]: item } }))}::jsonb`;
  const terms = [];
  if (value === "未知") terms.push(unknown(sql, reasonAt(path)));
  if (value === "不适用") terms.push(`${reasonAt(path)} = 'not_applicable'`);

  // 已知激活了哪些技能，但某一项的来源可能缺失。按原数组下标查对应原因。
  if (key === "activation" && (value === "未知" || value === "不适用")) {
    const reason =
      "(c.payload -> 'missing' ->> ('/observed/activated_skills/' || (a.n - 1)::text || '/source'))";
    const test =
      value === "未知" ? unknown("(a.item ->> 'source')", reason) : `${reason} = 'not_applicable'`;
    terms.push(`EXISTS (SELECT 1 FROM jsonb_array_elements(NULLIF(c.payload #> '{observed,activated_skills}', 'null'::jsonb))
       WITH ORDINALITY AS a(item,n) WHERE ${test})`);
  }
  // 真实的部门名、技能名、路由号可能恰好与空值文案相同。技能缺少名称时回退到 ID。
  if (key === "scene") terms.push(`${sql} = ${bind(value)}`);
  if (key === "dept" || key === "skill") {
    terms.push(contains([{ name: value }]));
    if (key === "skill") terms.push(contains([{ id: value, name: null }]));
    if (value === feature.empty) terms.push(`${sql} = '[]'`);
  }
  if (terms.length) return `(${terms.join(" OR ")})`;
  if (feature.empty === value) return `${sql} = '[]'`;
  const stored = storedValue(key, value);
  if (column) return `${column} = ${bind(stored)}`;
  if (feature.multiple && key !== "activation") return contains([stored]);
  if (key === "activation") return contains([{ source: stored }]);
  return contains(stored);
}

function metrics(filters: [string, string][], bind: Bind) {
  const exact: Record<string, number | boolean> = {};
  const tests: ((missing: string) => string)[] = [];
  for (const [key, value] of filters) {
    const sql = `(m.item ->> '${key}')`;
    if (value === "未知") tests.push((missing) => unknown(sql, metricReason(key, missing)));
    else if (value === "不适用")
      tests.push((missing) => `${metricReason(key, missing)} = 'not_applicable'`);
    else if (key === "definition_count") {
      const bucket = countBuckets.find((b) => b.label === value);
      if (!bucket) reject("validation_failed");
      if (bucket.value === "many") tests.push(() => `${sql}::numeric > 1`);
      else exact[key] = bucket.value;
    } else {
      const stored = storedValue(key, value);
      if (typeof stored !== "boolean") reject("validation_failed");
      exact[key] = stored;
    }
  }

  // 精确条件放在同一个数组元素内，保留 JSONB 包含索引路径。范围或缺项条件也需命中同一指标。
  if (!tests.length) {
    const query = JSON.stringify({ features: { metric_checks: [exact] } });
    const condition = bind(query);
    return {
      where: `c.payload @> ${condition}::jsonb`,
      target: `m.item @> (${condition}::jsonb #> '{features,metric_checks,0}')`,
    };
  }
  if (Object.keys(exact).length) {
    const values = bind(JSON.stringify(exact));
    tests.push(() => `m.item @> ${values}::jsonb`);
  }
  // Apply the same per-metric conditions to filtering and to the breakdown of matching Cases.
  const match = (missing: string) => tests.map((test) => test(missing)).join(" AND ");
  const target = match("s.missing");
  const exists = `EXISTS (SELECT 1 FROM ${targets} WHERE ${match("c.payload -> 'missing'")})`;
  const allNA = filters.every(([, v]) => v === "不适用");
  if (!allNA && !filters.every(([, v]) => v === "未知")) return { where: exists, target };
  // 无逐项记录时，明确不涉及指标的任务归入不适用，其余归入未知。
  const fallback = allNA ? "c.involves_metric IS FALSE" : "c.involves_metric IS NOT FALSE";
  return {
    where: `(${exists} OR (COALESCE(jsonb_array_length(${checks}), 0) = 0 AND ${fallback}))`,
    target,
  };
}

export function poolPredicate(q: string, picks: Record<string, string>, args: unknown[]) {
  const bind: Bind = (v) => "$" + args.push(v);
  const terms = [];
  if (q.includes("\0")) reject("validation_failed");
  const text = q.trim().toLowerCase();
  const revision = text.match(/^(.+)@v(\d+)$/);
  if (revision) {
    const [, id, version] = revision;
    if (/^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/.test(id)) {
      terms.push(`c.case_id = ${bind(id)}::uuid AND c.case_version::text = ${bind(version)}`);
    } else terms.push("FALSE");
  } else if (text) {
    const needle = bind(text);
    terms.push(
      `(strpos(c.case_id::text, ${needle}) > 0 OR strpos(lower(c.payload ->> 'question'), ${needle}) > 0)`,
    );
  }
  const metricFilters: [string, string][] = [];
  for (const [key, value] of Object.entries(picks)) {
    if (
      !options.has(key) ||
      !value ||
      value.length > 256 ||
      value.includes("\0") ||
      /[\uD800-\uDFFF]/u.test(value) ||
      (!byKey.get(key)?.dynamic && !options.get(key)?.includes(value))
    )
      reject("validation_failed");
    if (byKey.get(key)?.perMetric) metricFilters.push([key, value]);
    else terms.push(field(key, value, bind));
  }
  const metric = metricFilters.length ? metrics(metricFilters, bind) : undefined;
  if (metric) terms.push(metric.where);
  return { where: terms.join(" AND ") || "TRUE", target: metric?.target ?? "TRUE" };
}
