import type { EvalSource } from "@/contracts/evalops";
import { valueSets, type ValueSet, type EvalCode } from "../../contracts/evalops-values.ts";
export { groups, type Picks, type Filter } from "../../contracts/evalops-query.ts";

function names<K extends ValueSet>(key: K) {
  return Object.fromEntries(valueSets[key].map(({ value, label }) => [value, label])) as Record<
    EvalCode<K>,
    string
  >;
}

export const scenes = names("scenes");
export const labels = {
  origin: names("origin"),
  outputs: names("outputs"),
  mode: names("mode"),
  entry: names("entry"),
  device: names("device"),
  model: names("model"),
  selection: names("selection"),
  skillOrigin: names("skillOrigin"),
  metricOrigin: names("metricOrigin"),
  activated: names("activated"),
  goal: names("goal"),
  first: names("first"),
  action: names("action"),
  authorization: names("authorization"),
  delivery: names("delivery"),
  missing: names("missing"),
  boolean: names("boolean"),
  // 运行选择器可以展示未结算任务，候选样本的终态值域仅有三种。
  status: {
    ...names("status"),
    running: "运行中",
    paused: "已暂停",
    created: "已创建",
    waiting: "等待确认",
    cancelling: "取消中",
  },
  reason: {
    answered: "已回答",
    user_canceled: "用户取消",
    refused: "已拒绝",
    clarification_required: "待澄清",
    tool_timeout: "工具超时",
    draft_created: "已创建草稿",
    rejected: "已拒绝",
    timeout: "已超时",
    canceled: "已取消",
    failed: "失败",
  },
};

export function label(map: Record<string, string>, key: string | null) {
  return key === null ? "未知" : Object.hasOwn(map, key) ? map[key] : key;
}
export function show(value: boolean | string | number | null | undefined, fallback = "未知") {
  if (value == null) return fallback;
  return typeof value === "boolean" ? labels.boolean[value ? "true" : "false"] : String(value);
}
export function emptyReason(row: EvalSource, path: string) {
  return labels.missing[row.missing[path]] ?? "未知";
}
export function formatTime(value: string | null, timeZone: string) {
  if (!value) return "未采集";
  return new Date(value).toLocaleString("zh-CN", {
    timeZone,
    hour12: false,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function incomplete(source: EvalSource) {
  const f = source.features;
  const missing = (value: unknown, path: string) =>
    value == null && source.missing["/features/" + path] !== "not_applicable";
  return (
    missing(f.scenarios, "scenarios") ||
    (
      [
        "departments",
        "scenario_source",
        "input_mode",
        "skill_selection",
        "mentions_metric",
      ] as const
    ).some((key) => missing(f[key], key)) ||
    !!f.metric_checks?.some(
      (c, i) =>
        missing(c.metric_exists, `metric_checks/${i}/metric_exists`) ||
        missing(c.executable, `metric_checks/${i}/executable`),
    )
  );
}
export function summary(source: EvalSource) {
  const f = source.features,
    checks = f.metric_checks;
  if (f.involves_metric === false) return "不涉及指标";
  if (!checks?.length) return "待核实";
  if (checks.some((c) => c.conflict)) return "口径冲突";
  if (checks.some((c) => c.ambiguous)) return "口径有歧义";
  if (checks.some((c) => c.definition_exists === false)) return "缺少口径";
  if (checks.some((c) => c.metric_exists === false)) return "指标未登记";
  if (checks.some((c) => c.executable === false)) return "不可直接取数";
  return checks.every((c) => c.definition_exists && c.conflict === false && c.ambiguous === false)
    ? "口径明确"
    : "待核实";
}
export function outcome(source: EvalSource) {
  if (source.observed.board_published) return "看板已发布";
  if (source.observed.board_created) return "已建草稿";
  if (source.features.scenarios?.includes("board_create") && !source.observed.board_created)
    return source.observed.board_created === false ? "未建成" : "产出未知";
  return source.first_business_action
    ? labels.first[source.first_business_action]
    : label(labels.status, source.outcome.status);
}
