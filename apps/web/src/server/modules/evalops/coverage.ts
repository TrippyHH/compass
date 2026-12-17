import { registry, type Feature } from "../../../contracts/evalops-registry.ts";
import type { EvalCoverage, EvalCoverageField } from "../../../contracts/evalops.ts";
import type { EvalCode } from "../../../contracts/evalops-values.ts";
import { allowed, scopeArgs, type Available, type Scope } from "./visibility.ts";
import type { SqlClient } from "../../platform/db";

// validateCase 保证所有空值在 missing 下都有原因，整组为空时只登记父路径。
// 同一 Case 的复合字段以最靠前的结果计一次。已知值优先于不适用。
const outcomes = [
  "forbidden",
  "expired",
  "not_collected",
  "unknown",
  "known",
  "not_applicable",
  "manual",
] as const satisfies readonly (EvalCode<"missing"> | "known" | "manual")[];
type Outcome = (typeof outcomes)[number];
const rank = (result: Outcome) => outcomes.indexOf(result) + 1;
const ordered = `ARRAY[${outcomes.map((v) => `'${v}'`).join(",")}]::text[]`;
const known = rank("known");
const na = rank("not_applicable");
function reason(path: string) {
  return `coalesce(array_position(${ordered}, gaps ->> (${path})), ${known})`;
}

function one(path: string) {
  const parent = path.slice(0, path.lastIndexOf("/"));
  const leaf = reason(`'/${path}'`);
  return parent
    ? `CASE WHEN gaps ? '/${parent}' THEN ${reason(`'/${parent}'`)} ELSE ${leaf} END`
    : leaf;
}

const arrays = {
  metrics: "features/metric_checks",
  selected: "features/skills",
  activated: "observed/activated_skills",
  queries: "queries",
} as const;
function perItem(array: keyof typeof arrays, ...leaves: string[]) {
  const path = arrays[array];
  const children = leaves.map((leaf) => reason(`'/${path}/' || i || '/${leaf}'`));
  return `CASE WHEN gaps ? '/${path}' THEN ${reason(`'/${path}'`)}
          WHEN ${array}_size = 0 THEN ${na}
          ELSE (SELECT min(least(${children.join(",")})) FROM generate_series(0, ${array}_size - 1) AS t(i)) END`;
}
function prompt(mode: string) {
  return `CASE WHEN input_mode IS NULL THEN ${one("features/input_mode")}
    WHEN input_mode = '${mode}' THEN ${known} ELSE ${na} END`;
}

// 聚合依据是契约路径，界面名称、显示路径和枚举文案可以独立调整。
function expression({ key, level }: Feature): string {
  if (!/^[a-z_]+$/.test(key)) throw Error("Invalid coverage field");
  if (level === "P3") return String(rank("not_collected"));
  switch (key) {
    case "history_turns":
      // 候选库只统计运行快照，v2 未保留题面前文。
      return String(rank("not_collected"));
    case "scenarios":
    case "scenario_source":
      return `CASE WHEN product THEN ${rank("manual")} ELSE ${one("features/" + key)} END`;
    case "metric_exists":
    case "definition_exists":
    case "definition_count":
    case "ambiguous":
    case "conflict":
    case "executable":
    case "conflict_sources":
      return perItem("metrics", key);
    case "metric_origin":
      return perItem("metrics", "origin");
    case "skill_source":
      return perItem("selected", "source");
    case "skill_name":
      return perItem("selected", "name");
    case "chat_question":
      return prompt("chat");
    case "goal_question":
      return prompt("manual_goal");
    case "scene_id":
    case "actions":
    case "first_business_action":
    case "selected_metric":
      return one(key);
    case "board_created":
    case "board_published":
    case "goal_status":
      return one("observed/" + key);
    case "activated_skills":
      return `CASE WHEN activated_size = 0 THEN ${known} ELSE ${perItem("activated", "source")} END`;
    case "activated_skill_name":
      return perItem("activated", "name");
    case "captured_at":
    case "default_metric":
    case "memory_injected":
      return one("before/" + key);
    case "visible_metrics":
      return `least(${one("before/visible_metrics")},${one("before/visible_metric_count")})`;
    case "prior_metric":
      return `least(${one("before/has_prior_confirmation")},${one("before/prior_metric")})`;
    case "query_reference":
      return perItem("queries", "action_seq", "attempt_id");
    case "query_scope":
      return perItem("queries", "period", "scope");
    case "query_metric":
      return perItem("queries", "metric");
    case "authorization":
    case "dispatched_at":
    case "receipt_ref":
    case "after_stop":
      return perItem("queries", key);
    case "status":
    case "reason":
    case "delivery":
    case "answer_ref":
    case "result_refs":
      return one("outcome/" + key);
    case "elapsed_ms":
    case "model_calls":
    case "links":
      return one("observability/" + key);
    // v2 必填项。空金标不影响入库记录的完整性。
    case "tenant_id":
    case "workspace_id":
    case "root_run":
    case "task_id":
    case "revision":
    case "identity":
    case "missing":
    case "creator":
      return String(known);
    default:
      return one("features/" + key);
  }
}

function empty(): EvalCoverageField {
  return {
    known: 0,
    manual: 0,
    notApplicable: 0,
    reasons: { forbidden: 0, expired: 0, not_collected: 0, unknown: 0 },
  };
}

type Count = { key: string; outcome: number; n: number };
// 只读取授权快照的缺失索引、分支和列表长度。问题、回答和逐条特征均留在库内。
export async function readCoverage(
  db: SqlClient,
  scope: Scope,
  current: Map<string, Available>,
): Promise<EvalCoverage> {
  const sizes = Object.entries(arrays).map(
    ([name, path]) =>
      `jsonb_array_length(nullif(c.payload #> '{${path.replaceAll("/", ",")}}','null'::jsonb)) AS ${name}_size`,
  );
  const values = registry.map((f) => `('${f.key}',${expression(f)})`);
  const { rows } = await db.query<Count>(
    `WITH ${allowed}, facts AS MATERIALIZED (
       SELECT c.payload->'missing' AS gaps, c.input_mode, c.payload #>> '{features,scenario_source}'='product' AS product,
              ${sizes.join(",")}
       FROM allowed JOIN web.evalops_case c USING(case_id)
     )
     SELECT k.key, k.outcome, count(*)::int AS n
     FROM facts CROSS JOIN LATERAL (VALUES ${values.join(",")}) AS k(key,outcome)
     GROUP BY k.key, k.outcome`,
    scopeArgs(scope, current),
  );
  const fields = Object.fromEntries(registry.map((f) => [f.key, empty()]));
  let total = 0;
  for (const { key, outcome, n } of rows) {
    const field = fields[key];
    if (key === registry[0].key) total += n;
    const label = outcomes[outcome - 1];
    if (label === "not_applicable") field.notApplicable += n;
    else if (label === "known" || label === "manual") {
      field.known += n;
      if (label === "manual") field.manual += n;
    } else field.reasons[label] += n;
  }
  return { total, fields };
}
