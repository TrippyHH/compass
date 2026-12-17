import type { CaseMetricCheck } from "@/contracts/evalops";
import type { Fields, SetCandidate } from "@/contracts/evalops-sets";
import { UiButton } from "@/components/ui/button";
import { labels, show } from "./fields";
import { Select, strings } from "./set-common";

const checkLabels = {
  subject: "指标名称",
  origin: "指标来源",
  metric_exists: "指标存在",
  definition_exists: "口径存在",
  definition_count: "口径数量",
  executable: "可执行",
  ambiguous: "指标歧义",
  conflict: "口径冲突",
  conflict_sources: "冲突来源",
};
const binaryLabels = {
  metric_exists: "指标存在",
  definition_exists: "口径存在",
  executable: "可执行",
  ambiguous: "指标歧义",
  conflict: "口径冲突",
};
const relatedLabels = {
  mentions_metric: "提到指标",
  specifies_definition: "指定口径",
  metric_terms: "指标原词",
};
const scopeLabels = { period_given: "明确期间", scope_given: "明确范围" };
export const metricLabels = {
  involves_metric: "涉及指标",
  ...relatedLabels,
  ...checkLabels,
  ...scopeLabels,
};
export const contextLabels = {
  departments: "所属部门",
  input_mode: "发起模式",
  skill_selection: "技能选择",
  follow_up: "追问",
  entry: "入口",
  device_type: "设备",
  model_selection: "模型选择",
  dimensions: "分析维度",
};
export const extraLabels = { ...contextLabels, ...metricLabels };
const maps: Record<string, Record<string, string>> = {
  input_mode: labels.mode,
  skill_selection: labels.selection,
  device_type: labels.device,
  entry: labels.entry,
  model_selection: labels.model,
  origin: labels.metricOrigin,
};
type Binary = boolean | null;
type Check = CaseMetricCheck;
const emptyCheck: Check = {
  subject: "",
  origin: null,
  metric_exists: null,
  definition_exists: null,
  definition_count: null,
  executable: null,
  ambiguous: null,
  conflict: null,
  conflict_sources: null,
};
function checks(f: Fields): Check[] {
  return Array.isArray(f.metric_checks) ? f.metric_checks : [];
}
function format(v: unknown, key: string): string[] {
  if (key === "departments" && Array.isArray(v)) return v.map((d) => d.name);
  if (Array.isArray(v)) return v.length ? strings(v) : ["无"];
  if (typeof v === "string") return [maps[key]?.[v] ?? v];
  if (typeof v === "number" && key === "definition_count") return [v > 1 ? "多个" : v + " 个"];
  return [typeof v === "boolean" ? show(v) : "未知"];
}
function metricValues(check: Check, key: string) {
  if (key === "conflict_sources" && check.conflict === false) return ["不适用"];
  return format(check[key as keyof Check], key);
}
export function extraValues(c: SetCandidate, key: string) {
  const f = c.features;
  if (f.involves_metric === false && (key in checkLabels || key in relatedLabels))
    return ["不适用"];
  if (key === "metric_terms" && f.mentions_metric === false) return ["不适用"];
  if (key in checkLabels)
    return checks(f).length ? checks(f).flatMap((m) => metricValues(m, key)) : ["未知"];
  return format(f[key], key);
}
// 过滤时让所有逐指标条件命中同一行，避免不同指标分别满足造成误选。
export function sameMetric(c: SetCandidate, picks: Record<string, string>) {
  const entries = Object.entries(picks).filter(([key]) => key in checkLabels);
  if (!entries.length || !checks(c.features).length) return true;
  return checks(c.features).some((m) =>
    entries.every(([key, v]) => metricValues(m, key).includes(v)),
  );
}
function BinaryField({
  title,
  value,
  change,
}: {
  title: string;
  value: unknown;
  change: (v: Binary) => void;
}) {
  return (
    <label>
      {title}
      <Select
        title={title}
        options={labels.boolean}
        empty="未知"
        value={value == null ? "" : String(value)}
        change={(v) => change(v === "" ? null : v === "true")}
      />
    </label>
  );
}
function list(text: string) {
  return text.split(/[、,，\n]/);
}
function clean(value: unknown) {
  return [
    ...new Set(
      strings(value)
        .map((s) => s.trim())
        .filter(Boolean),
    ),
  ];
}
function related(f: Fields): Fields {
  const involved = f.involves_metric;
  const active = involved === true;
  const mentions = active ? (f.mentions_metric ?? null) : null;
  return {
    involves_metric: involved ?? null,
    mentions_metric: mentions,
    specifies_definition: active ? (f.specifies_definition ?? null) : null,
    metric_terms: mentions === true ? clean(f.metric_terms) : mentions === false ? [] : null,
    metric_checks: active
      ? checks(f).map((m) => ({
          ...m,
          subject: m.subject.trim(),
          conflict_sources:
            m.conflict === true ? clean(m.conflict_sources) : m.conflict === false ? [] : null,
        }))
      : involved === false
        ? []
        : null,
  };
}
export function prepareLabels(values: Fields, labels: Fields) {
  const result = { ...values };
  if ("dimensions" in values) result.dimensions = clean(values.dimensions);
  if (
    Object.keys(values).some((key) =>
      ["involves_metric", "metric_checks", ...Object.keys(relatedLabels)].includes(key),
    )
  ) {
    Object.assign(result, related(labels));
    if (result.involves_metric === true && !checks(result).length)
      return { error: "请至少添加一项指标。", field: "涉及指标" };
    if (result.mentions_metric === true && !strings(result.metric_terms).length)
      return { error: "请填写本轮问题中的指标原词。", field: "指标原词" };
    for (const [i, m] of checks(result).entries()) {
      const prefix = "指标 " + (i + 1) + " · ";
      if (!m.subject || !m.origin)
        return {
          error: prefix + "请填写名称与来源。",
          field: prefix + (!m.subject ? "名称" : "来源"),
        };
      if (m.conflict && !m.conflict_sources?.length)
        return { error: prefix + "请补充冲突来源。", field: prefix + "冲突来源" };
      if (m.executable && m.definition_exists !== true)
        return { error: prefix + "可执行时须确认口径存在。", field: prefix + "可执行" };
      if (
        m.definition_count != null &&
        (!Number.isSafeInteger(m.definition_count) || m.definition_count < 0)
      )
        return { error: prefix + "口径数量须为非负整数。", field: prefix + "口径数量" };
    }
  }
  return { result };
}
export function MetricFields({ f, patch }: { f: Fields; patch: (v: Fields) => void }) {
  const items = checks(f);
  const change = (i: number, p: Partial<Check>) =>
    patch({ metric_checks: items.map((m, j) => (i === j ? { ...m, ...p } : m)) });
  return (
    <details>
      <summary>指标与口径 · {show(f.involves_metric as Binary)}</summary>
      <div className="sets-singles">
        <BinaryField
          title="涉及指标"
          value={f.involves_metric}
          change={(v) =>
            patch({
              involves_metric: v,
              ...(v && !items.length ? { metric_checks: [emptyCheck] } : {}),
            })
          }
        />
        {f.involves_metric === true && (
          <>
            <BinaryField
              title="提到指标"
              value={f.mentions_metric}
              change={(v) => patch({ mentions_metric: v })}
            />
            <BinaryField
              title="指定口径"
              value={f.specifies_definition}
              change={(v) => patch({ specifies_definition: v })}
            />
          </>
        )}
      </div>
      {f.involves_metric === true && (
        <>
          {f.mentions_metric === true && (
            <label>
              指标原词
              <input
                aria-label="指标原词"
                placeholder="多项用顿号分隔"
                value={strings(f.metric_terms).join("、")}
                onChange={(e) => patch({ metric_terms: list(e.target.value) })}
              />
            </label>
          )}
          {items.map((m, i) => {
            const prefix = "指标 " + (i + 1) + " · ";
            return (
              <section className="sets-record" key={i}>
                <div className="sets-row">
                  <b>指标 {i + 1}</b>
                  <UiButton
                    variant="quiet"
                    onClick={() => patch({ metric_checks: items.filter((_, j) => j !== i) })}
                  >
                    移除指标 {i + 1}
                  </UiButton>
                </div>
                <div className="sets-singles">
                  <label>
                    名称
                    <input
                      aria-label={prefix + "名称"}
                      value={m.subject}
                      onChange={(e) => change(i, { subject: e.target.value })}
                    />
                  </label>
                  <label>
                    来源
                    <Select
                      title={prefix + "来源"}
                      empty="选择来源"
                      options={labels.metricOrigin}
                      value={m.origin ?? ""}
                      change={(v) => change(i, { origin: (v || null) as Check["origin"] })}
                    />
                  </label>
                  <label>
                    口径数量
                    <input
                      aria-label={prefix + "口径数量"}
                      type="number"
                      min="0"
                      step="1"
                      placeholder="未知"
                      value={m.definition_count ?? ""}
                      onChange={(e) => {
                        const n = e.target.value === "" ? null : Number(e.target.value);
                        change(i, {
                          definition_count: n,
                          definition_exists: n == null ? null : n > 0,
                        });
                      }}
                    />
                  </label>
                  {Object.entries(binaryLabels).map(([key, title]) =>
                    key === "definition_exists" && m.definition_count != null ? (
                      <p key={key}>
                        {title}　{show(m.definition_exists)}
                      </p>
                    ) : (
                      <BinaryField
                        key={key}
                        title={prefix + title}
                        value={m[key as keyof Check]}
                        change={(v) => change(i, { [key]: v })}
                      />
                    ),
                  )}
                </div>
                {m.conflict && (
                  <label>
                    冲突来源
                    <input
                      aria-label={prefix + "冲突来源"}
                      placeholder="多项用顿号分隔"
                      value={strings(m.conflict_sources).join("、")}
                      onChange={(e) => change(i, { conflict_sources: list(e.target.value) })}
                    />
                  </label>
                )}
              </section>
            );
          })}
          <UiButton
            variant="secondary"
            onClick={() => patch({ metric_checks: [...items, emptyCheck] })}
          >
            添加指标
          </UiButton>
        </>
      )}
      <div className="sets-singles">
        {Object.entries(scopeLabels).map(([key, title]) => (
          <BinaryField key={key} title={title} value={f[key]} change={(v) => patch({ [key]: v })} />
        ))}
        <label>
          分析维度
          <input
            placeholder="多项用顿号分隔"
            value={strings(f.dimensions).join("、")}
            onChange={(e) => patch({ dimensions: list(e.target.value) })}
          />
        </label>
      </div>
    </details>
  );
}
