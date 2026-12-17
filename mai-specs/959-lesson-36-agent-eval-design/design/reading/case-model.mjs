// 第 36 课的表结构固定在 0012。图和窄屏说明共用列定义，快照字段来自相同版本的样本契约。
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { registry } from "../../../../apps/web/src/contracts/evalops-registry.ts";

const read = (file) => readFile(new URL(file, import.meta.url), "utf8");
const db = "../../../../apps/web/db/main/migrations/";
const base = await read(db + "0011_evalops.sql");
const projection = await read(db + "0012_evalops_search.sql");
const schema = JSON.parse(await read("../../spec/schema/case-v2.schema.json"));
const names = new Map(registry.map((field) => [field.path, field.name]));
const descriptions = {
  case_id: ["样本编号", "主键"],
  case_version: ["样本修订", "固定为 1"],
  tenant_id: ["租户", "与工作区构成复合外键"],
  workspace_id: ["工作区", "关联 workspace.id"],
  source_kind: ["来源类型", "本课入口仅开放 run"],
  task_id: ["根任务", "source_ref.run_ids[0]"],
  created_at: ["入库时间", "按时间倒序排列"],
  payload: ["完整快照", "Case v2 · 24 个顶层键"],
};
const fields = base.split("CREATE TABLE web.evalops_case (")[1].split("  UNIQUE")[0];
export const written = [...fields.matchAll(/^  (\w+) (\w+) (?:PRIMARY KEY|NOT NULL)/gm)].map(
  ([, name, type]) => [name, type, ...descriptions[name]],
);
export const generated = [
  ...projection.matchAll(
    /^  ADD COLUMN (\w+) (\w+) GENERATED ALWAYS AS .*?payload [#-]>> '([^']+)'.* STORED/gm,
  ),
].map(([, name, type, keys]) => {
  const path = keys.replace(/[{}]/g, "").replaceAll(",", ".");
  const label = path === "outcome.status" ? "任务终态" : names.get(path.replace(/^features\./, ""));
  assert.ok(label, "缺少列说明 " + name);
  return [name, type, label, path];
});
assert.equal(written.length, 8);
assert.equal(generated.length, 15);
assert.ok(generated.every((c, i) => c[3].startsWith("features.") === i < 11));
assert.equal(new Set([...written, ...generated].map((c) => c[0])).size, 23);

const labels = {
  dataset_id: "工作区候选库标识，按租户和工作区生成",
  case_id: "样本编号，与表主键相同",
  case_version: "样本修订号，当前入库固定为 1",
  state: "候选状态",
  schema_version: "样本结构版本",
  dictionary_version: "特征字典版本",
  source_ref: "来源任务与有序运行清单",
  kind: "来源类型，入库仅接受 run",
  task_id: "根任务编号，对应运行清单首项",
  run_ids: "按顺序关联的 Run，首项为根运行",
  question: "起始提问原文，保留手动 Goal 追加引导语前的内容",
  features: "提问条件与题目特征",
  observed: "实际运行和产出",
  queries: "查询尝试、授权与回执",
  before: "首次业务动作前的可见条件",
  outcome: "结算与交付",
  observability: "调用统计与观测引用",
  missing: "缺失字段的 JSON Pointer 与原因",
  gold: "预留金标，候选阶段固定为空",
  created_by: "确认入库的操作者",
  created_at: "样本入库时间",
  "features.skills[]": "提交时所选的技能及来源",
  "features.metric_checks[]": "每个指标单独记录一组判断",
  subject: "目标指标原词",
  origin: "指标目标的来源",
  "observed.activated_skills[]": "实际激活的技能",
  "observed.activated_skills[].source": "技能激活来源",
  "observed.activated_skills[].id": "实际激活的技能编号",
  visible_metrics: "首轮可见的指标版本",
  visible_metric_count: "首轮可见版本数",
  has_prior_confirmation: "前文是否已确认口径",
  prior_metric: "前文已确认的指标版本",
  seq: "任务内动作序号",
  run_id: "运行编号",
  step_id: "步骤编号",
  at: "动作发生时间",
  type: "动作类型",
  metric: "动作关联的指标版本",
  action_seq: "对应业务动作的序号",
  attempt_id: "查询尝试编号",
  "queries[].period": "查询期间",
  scope: "查询范围",
  from: "起始业务日",
  to: "结束业务日",
  timezone: "业务时区",
  status: "任务终态",
  ended_at: "任务结束时间",
  model: "模型标识",
  prompt_generation: "提示词版本",
  trace_id: "追踪编号",
  snapshot_ref: "快照引用",
  semantic_version: "语义版本",
  id: "编号",
  version: "版本",
  name: "名称",
  "features.departments[].id": "部门编号",
  "features.departments[].name": "部门名称",
};
const resolve = (node) => (node.$ref ? schema.$defs[node.$ref.split("/").at(-1)] : node);
const types = { integer: "整数", string: "文本", boolean: "布尔", object: "对象", null: "null" };
function shape(raw) {
  const node = resolve(raw);
  if (node.anyOf) {
    const choices = node.anyOf.filter((v) => v.type !== "null");
    assert.equal(choices.length, 1);
    return { ...shape(choices[0]), nullable: true };
  }
  if (node.type === "array") {
    const inner = shape(node.items);
    return {
      kind: inner.kind + "数组",
      properties: inner.properties,
      required: inner.required,
      list: true,
    };
  }
  if (node.enum) return { kind: "枚举", nullable: node.enum.includes(null) };
  if (node.const !== undefined) return { kind: "固定值 " + node.const };
  const options = [node.type].flat();
  const kind = { "date-time": "时间戳", date: "日期" }[node.format] ?? types[options[0]];
  assert.ok(kind, JSON.stringify(node));
  return {
    kind,
    nullable: options.length > 1 && options.includes("null"),
    properties: node.properties,
    required: node.required,
  };
}

const rows = [];
function walk(parent, prefix = "") {
  for (const [key, entry] of Object.entries(parent.properties)) {
    const path = prefix + key;
    const value = shape(entry);
    const displayed = path + (value.list ? "[]" : "");
    const label =
      labels[displayed] ?? names.get(displayed.replace(/^features\./, "")) ?? labels[key];
    assert.ok(label, "缺少快照字段说明 " + displayed);
    const type = [
      value.kind,
      value.nullable ? "可空" : "",
      parent.required.includes(key) ? "" : "可省略",
    ]
      .filter(Boolean)
      .join(" · ");
    rows.push([path, type, label]);
    if (value.properties) walk(value, displayed + ".");
  }
}
walk(schema);
assert.equal(Object.keys(schema.properties).length, 24);
assert.equal(Object.keys(schema.$defs.features.properties).length, 31);
for (const [name, type, , path] of generated) {
  const field = rows.find(([key]) => key === path);
  assert.ok(
    field && (type === "boolean" ? field[1].startsWith("布尔") : /^(枚举|文本)/.test(field[1])),
    "生成列来源与快照不一致 " + name,
  );
}

const groups = [
  ["快照顶层", "24 个键 · 身份、来源、版本与内容", (p) => !p.includes(".")],
  ["提问条件", "features · 31 个直接字段", (p) => /^features\.[^.]+$/.test(p)],
  ["部门、技能与逐指标判定", "features 内的数组成员", (p) => /^features\.[^.]+\[\]\./.test(p)],
  [
    "首轮条件与实际动作",
    "before、actions、selected_metric",
    (p) => /^(before|actions|selected_metric)(\.|\[)/.test(p),
  ],
  ["查询与交付", "queries、observed、outcome", (p) => /^(queries|observed|outcome)(\.|\[)/.test(p)],
  ["任务来源与观测", "source_ref、observability", (p) => /^(source_ref|observability)\./.test(p)],
];
for (const [path] of rows) {
  assert.equal(
    groups.filter(([, , match]) => match(path)).length,
    1,
    "每条路径应有且仅有一个分组 " + path,
  );
}
const tick = (s) => "\x60" + s + "\x60";
export const fieldGuide = groups
  .map(([name, detail, match]) => {
    const group = rows.filter(([path]) => match(path));
    return [
      "#### " + name + " · " + detail,
      "",
      "| 快照路径 | 类型 | 含义 |",
      "| --- | --- | --- |",
      ...group.map(([p, type, label]) => "| " + tick(p) + " | " + type + " | " + label + " |"),
    ].join("\n");
  })
  .join("\n\n");

export const columnGuide = [
  "#### 23 个表列 · 按名称、类型和来源查找",
  "",
  "每个生成列的来源路径从 " +
    tick("payload") +
    " 开始。上游值缺失时列值为 SQL NULL。快照的 " +
    tick("missing") +
    " 记录缺失原因。",
  "",
  "| 表列 | SQL 类型 | 含义 | 写入规则或来源路径 |",
  "| --- | --- | --- | --- |",
  ...written.map(
    ([name, type, label, detail]) =>
      "| " + tick(name) + " | " + type + " | " + label + " | " + detail + " |",
  ),
  ...generated.map(
    ([name, type, label, path]) =>
      "| " + tick(name) + " | " + type + " | " + label + " | 自动生成 · " + tick(path) + " |",
  ),
].join("\n");
