// Independent in-memory oracle for checking the PostgreSQL filters against the v2 fixture set.
import { byKey } from "../../src/contracts/evalops-query";
import type { EvalRow, EvalSource } from "../../src/contracts/evalops";
import {
  groups as definitions,
  show,
  label,
  labels,
  scenes,
  incomplete,
  type Picks,
  type Filter as Definition,
} from "../../src/features/evalops/fields";
type Filter = Definition & { values?: (row: EvalSource) => string[] };
const values: Record<string, (s: EvalSource) => string[]> = {
  dept: (s) => s.features.departments?.map((d) => d.name) ?? ["未知"],
  skill: (s) => s.features.skills?.map((d) => d.name ?? d.id) ?? ["未知"],
  uses: (s) => s.features.scenarios?.map((v) => scenes[v]) ?? ["未知"],
  outputs: (s) => s.features.requested_outputs?.map((v) => labels.outputs[v]) ?? ["未知"],
  mode: (s) => [label(labels.mode, s.features.input_mode)],
  skillSource: (s) => [label(labels.selection, s.features.skill_selection)],
  related: (s) => [show(s.features.involves_metric)],
  mention: (s) => [show(s.features.mentions_metric)],
  specified: (s) => [show(s.features.specifies_definition)],
  device: (s) => [label(labels.device, s.features.device_type)],
  entry: (s) => [label(labels.entry, s.features.entry)],
  model: (s) => [label(labels.model, s.features.model_selection)],
  hasPeriod: (s) => [show(s.features.period_given)],
  hasScope: (s) => [show(s.features.scope_given)],
  created: (s) => [show(s.observed.board_created)],
  published: (s) => [show(s.observed.board_published)],
  goal: (s) => [label(labels.goal, s.observed.goal_status)],
  activation: (s) =>
    !s.observed.activated_skills
      ? ["未知"]
      : s.observed.activated_skills.length
        ? s.observed.activated_skills.map((d, i) =>
            s.missing[`/observed/activated_skills/${i}/source`] === "not_applicable"
              ? "不适用"
              : label(labels.activated, d.source),
          )
        : ["未激活"],
  action: (s) => [label(labels.first, s.first_business_action)],
  scene: (s) => [s.scene_id ?? "未知"],
  status: (s) => [label(labels.status, s.outcome.status)],
  quality: (s) => [incomplete(s) ? "有缺项" : "特征齐全"],
};
export function groups(rows: EvalRow[]): Filter[][] {
  const all = (key: string) => rows.flatMap((r) => (r.record ? values[key](r.record) : []));
  return definitions({ dept: all("dept"), skill: all("skill"), scene: all("scene") }).map((group) =>
    group.map((f) => ({ ...f, values: values[f.key] })),
  );
}
function matchesMetrics(row: EvalSource, terms: Filter[], picks: Picks) {
  const { metric_checks: targets, involves_metric: related } = row.features;
  if (!targets?.length)
    return terms.every((t) => picks[t.key] === (related === false ? "不适用" : "未知"));
  // 条件同时落在一个指标上，避免把 A 的口径与 B 的冲突拼成一项。
  return targets.some((target, i) =>
    terms.every(({ key }) => {
      const v = target[key as keyof typeof target];
      if (Array.isArray(v)) throw new Error("unexpected multi-value metric filter");
      const actual =
        v == null
          ? row.missing[`/features/metric_checks/${i}/${key}`] === "not_applicable"
            ? "不适用"
            : "未知"
          : typeof v === "number"
            ? v > 1
              ? "多个"
              : v + " 个"
            : show(v);
      return picks[key] === actual;
    }),
  );
}
export function filtered(rows: EvalRow[], filters: Filter[], picks: Picks, q: string) {
  const text = q.trim().toLowerCase(),
    search = text.match(/^(.+)@v(\d+)$/);
  const selected = filters.filter((f) => picks[f.key]);
  const targets = selected.filter((f) => !f.values);
  return rows.filter(({ case_id, case_version, record }) => {
    if (search) {
      if (case_id.toLowerCase() !== search[1] || String(case_version) !== search[2]) return false;
    } else if (
      text &&
      !case_id.toLowerCase().includes(text) &&
      !record?.question.toLowerCase().includes(text)
    )
      return false;
    if (!selected.length) return true;
    if (!record) return false;
    return (
      (!targets.length || matchesMetrics(record, targets, picks)) &&
      selected.every((f) => {
        if (!f.values) return true;
        if (record.missing["/" + byKey.get(f.key)?.path] === "not_applicable")
          return picks[f.key] === "不适用";
        const vals = f.values(record);
        return vals.length ? vals.includes(picks[f.key]) : picks[f.key] === "无";
      })
    );
  });
}
