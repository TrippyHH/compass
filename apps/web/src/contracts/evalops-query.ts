import type { EvalPool } from "./evalops.ts";
import { registry } from "./evalops-registry.ts";

export type Picks = Record<string, string>;
export type Filter = { key: string; title: string; options: string[] };
export const queryFields = registry.flatMap((field) => {
  const filter = field.filter;
  if (!filter) return [];
  const { key, path, title, perMetric } = filter;
  return [
    {
      ...filter,
      title: title ?? field.name,
      path: path ?? (perMetric ? `features/metric_checks/${key}` : `features/${field.key}`),
      options: field.options,
      dynamic: field.dynamic,
      boolean: field.values === "boolean",
      multiple: !!perMetric || field.kind === "multi_enum" || field.kind === "dynamic_multi",
    },
  ];
});

export const byKey = new Map(queryFields.map((field) => [field.key, field]));
export const dimensions = queryFields
  .filter((field) => field.dimension)
  .sort((a, b) => (a.dimension ?? 0) - (b.dimension ?? 0));

// 保留已发布的筛选协议。完整性和数量分档属于查询条件，均不写入样本。
export const countBuckets = [
  { label: "0 个", value: 0 },
  { label: "1 个", value: 1 },
  { label: "多个", value: "many" },
] as const;

export function groups(options?: EvalPool["options"]): Filter[][] {
  const filters = ["常用", "指标", "提交", "结果"].map((group) =>
    queryFields
      .filter((field) => field.group === group)
      .map((field) => {
        const { key, title, dynamic, empty } = field;
        const values = dynamic
          ? (options?.[dynamic] ?? [])
          : key === "definition_count"
            ? countBuckets.map((bucket) => bucket.label)
            : field.options.map(({ label }) => label);
        const extra = key === "status" ? [] : ["未知", "不适用"];
        return {
          key,
          title,
          options: [...new Set([...values, ...(empty ? [empty] : []), ...extra])],
        };
      }),
  );
  filters[3].push({ key: "quality", title: "特征完整性", options: ["特征齐全", "有缺项"] });
  return filters;
}
