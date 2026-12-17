// 仅由公开题稿派生空白分工表。真实工作区、运行和复核信息另存受控副本。
import { readFileSync, writeFileSync } from "node:fs";
import assert from "node:assert/strict";
const read = (path) => JSON.parse(readFileSync(new URL(path, import.meta.url), "utf8"));
const { topics } = read("../../spec/cases/topics.json");
const batches = readFileSync(new URL("../generation-plan.jsonl", import.meta.url), "utf8")
  .trim()
  .split("\n")
  .map((line) => JSON.parse(line));
const batchByTopic = new Map(
  batches.flatMap((batch) => batch.slots.map((slot) => [slot.topic_id, batch.batch_id])),
);
assert.equal(batches.length, 27);
assert.equal(batchByTopic.size, 260);
const plans = read("../../spec/benchmark-plans.json");
const { scenes } = read(
  "../../../../apps/agent/src/compass_agent/prompts/support/routing/scenes.json",
);
const unique = (arr) => new Set(arr).size;
const count = (arr, pred) => arr.filter(pred).length;
const sourceRows = [],
  reviewRows = [],
  pairs = new Map(),
  routes = [];
const familyGroup = new Map();
const attachments = new Set([
  "C100",
  "C103",
  "C111",
  "C118",
  "C123",
  "C135",
  "C136",
  "C138",
  "C171",
  "C172",
  "C175",
  "C176",
  "C185",
  "C191",
]);
function materials(x, m) {
  if (m.set_code === "E01") return attachments.has(x.topic_id) ? "J+资料核验" : "J";
  if (m.set_code === "E02") return "M";
  const prefix = m.setup.split(/[，。]/u)[0].replace(/\s/g, "");
  if (/^M\d+\+[RW]$/u.test(prefix)) return prefix.replace(/\d+/gu, "");
  if (["R资料库", "R商品目录"].includes(prefix)) return "R";
  assert.match(prefix, /^[RHWPM]$/u, x.topic_id);
  return prefix;
}
for (const t of topics) {
  const { topic_id: id, family_id: family, proposed_partition: partition, memberships: ms } = t;
  assert.equal(t.blind_eligible, false);
  assert.ok(family && t.question && ms.length);
  assert.ok(["validation", "test"].includes(partition));
  assert.equal(familyGroup.get(family) ?? partition, partition);
  familyGroup.set(family, partition);
  assert.equal(unique(ms.map((m) => m.set_code)), ms.length);
  const smoke = ms.some((m) => m.smoke);
  const band = partition === "test" ? "C 整族换题" : smoke ? "A 首批取题" : "B 验证补题";
  const intent = partition === "test" ? "仅保留名额，另找未曝光母题" : "按族生成，核对题面与素材";
  const refs = [...new Set(ms.flatMap((m) => materials(t, m).split("+")))].join("+");
  const modelBatch = batchByTopic.get(id);
  assert.ok(modelBatch);
  sourceRows.push([
    band,
    id,
    family,
    t.question,
    t.context,
    t.planned_source,
    ms.map((m) => m.set_code).join("/"),
    refs,
    t.context === "无" ? "核对本轮" : "拆分前文与环境",
    intent,
    "待制题",
    "",
    "",
    "",
    "",
    "",
    "",
    "",
    modelBatch,
    ...Array(8).fill(""),
  ]);
  for (const m of ms) {
    const plan = plans.find((p) => p.code === m.set_code);
    assert.equal(m.method, plan.invocation.method);
    assert.ok(m.expected && m.gold_production && m.setup);
    assert.equal(m.review_status, "Pending");
    if (partition === "test") {
      assert.equal(m.target_level, "Gold");
      assert.ok(!m.smoke);
    }
    const wave = partition === "test" ? "C 换题后制标" : m.smoke ? "A 冒烟复核" : "B 验证补标";
    reviewRows.push([
      wave,
      id,
      family,
      m.set_code,
      m.method,
      m.stratum,
      m.answer_type ?? "",
      m.pair_id ?? "",
      materials(t, m),
      m.target_level,
      m.setup,
      m.gold_production,
      "Pending",
      ...Array(10).fill(""),
      modelBatch,
      ...Array(4).fill(""),
    ]);
    if (m.set_code === "E01") {
      assert.ok(scenes[m.scene_id]);
      routes.push({ partition, m });
      if (m.stratum === "相近意图") {
        assert.ok(m.pair_id);
        const group = pairs.get(m.pair_id) ?? [];
        group.push({ m, family });
        pairs.set(m.pair_id, group);
      }
    }
  }
}
assert.equal(unique(topics.map((t) => t.topic_id)), 260);
assert.equal(unique(topics.map((t) => t.question)), 260);
assert.equal(sourceRows.length, 260);
assert.equal(reviewRows.length, 280);
assert.equal(familyGroup.size, 239);
assert.equal(
  count([...familyGroup.values()], (p) => p === "test"),
  99,
);
assert.equal(
  count(topics, (t) => t.context !== "无"),
  116,
);
assert.equal(
  count(topics, (t) => t.memberships.length === 1),
  241,
);
assert.equal(
  count(topics, (t) => t.memberships.length === 2),
  18,
);
assert.deepEqual(
  topics.filter((t) => t.memberships.length === 3).map((t) => t.topic_id),
  ["C080"],
);
assert.deepEqual(
  ["A", "B", "C"].map((c) => count(sourceRows, (r) => r[0].startsWith(c))),
  [7, 149, 104],
);
assert.deepEqual(
  ["A", "B", "C"].map((c) => count(reviewRows, (r) => r[0].startsWith(c))),
  [8, 160, 112],
);
assert.equal(plans.flatMap((p) => p.plan.strata).length, 25);
for (const { code, plan } of plans) {
  const members = topics.flatMap((t) =>
    t.memberships.filter((m) => m.set_code === code).map((m) => ({ m, p: t.proposed_partition })),
  );
  assert.equal(members.length, plan.target);
  assert.equal(
    count(members, (x) => x.m.smoke),
    { E01: 2, E02: 2, E03: 1, E04: 3 }[code],
  );
  assert.equal(
    count(members, (x) => x.m.target_level === "Silver"),
    { E01: 78, E02: 25, E03: 6, E04: 8 }[code],
  );
  for (const part of ["validation", "test"])
    assert.equal(
      count(members, (x) => x.p === part),
      plan[part],
    );
  for (const s of plan.strata) {
    const inLayer = members.filter((x) => x.m.stratum === s.label);
    assert.equal(inLayer.length, s.target);
    assert.equal(unique(inLayer.map((x) => x.p)), 2);
    if (s.answer_type) assert.ok(inLayer.every((x) => x.m.answer_type === s.answer_type));
  }
}
const rule = plans.find((p) => p.code === "E01").plan.coverage;
assert.equal(unique(Object.values(scenes).map((s) => s.category_id)), rule.primary_categories);
assert.equal(Object.keys(scenes).length, rule.secondary_scenes);
for (const sc of Object.keys(scenes)) {
  const group = routes.filter((x) => x.m.scene_id === sc);
  assert.ok(group.length >= rule.minimum_per_scene, sc);
  for (const [p, n] of Object.entries(rule.basic_per_scene)) {
    assert.equal(
      count(group, (x) => x.partition === p && x.m.stratum === "基础意图"),
      n,
      sc,
    );
  }
}
assert.equal(pairs.size, rule.contrast_pairs);
for (const group of pairs.values()) {
  assert.equal(group.length, 2);
  const [a, b] = group;
  assert.equal(a.family, b.family);
  assert.notEqual(a.m.scene_id, b.m.scene_id);
  assert.equal(a.m.alternative.split(" ")[0], b.m.scene_id);
  assert.equal(b.m.alternative.split(" ")[0], a.m.scene_id);
}
function csv(file, header, rows) {
  const cells = [
    header,
    ...rows.sort((a, b) => a[0].localeCompare(b[0]) || a[1].localeCompare(b[1])),
  ];
  for (const r of rows) assert.equal(r.length, header.length);
  const line = (r) =>
    r
      .map((s) => {
        assert.doesNotMatch(s, /^\s*[=+\-@]/u);
        return '"' + s.replaceAll('"', '""') + '"';
      })
      .join(",");
  // 不覆盖人员回填的副本。两个固定文件仅供生成和分发空模板。
  writeFileSync(
    new URL("../" + file, import.meta.url),
    "\uFEFF" + cells.map(line).join("\n") + "\n",
  );
}
csv(
  "case-plan.csv",
  [
    "取题批次",
    "公开位置",
    "公开母题",
    "公开题稿",
    "原始题设",
    "计划题源",
    "归属",
    "备料提示",
    "上下文",
    "操作",
    "状态",
    "实际题号",
    "实际母题",
    "实际题源",
    "目标任务（仅 Run）",
    "来源修订",
    "Case ID",
    "Case 修订",
    "模型批次",
    "入库来源类型",
    "命名空间",
    "外部题号",
    "题源摘要",
    "包号与包修订",
    "包摘要",
    "变更计划摘要",
    "导入回执 ID",
  ],
  sourceRows,
);
csv(
  "review-plan.csv",
  [
    "制标批次",
    "公开位置",
    "公开母题",
    "集合代号",
    "方法",
    "主分层",
    "回答题型",
    "对照号",
    "备料提示",
    "目标等级",
    "准备条件",
    "独立稿提交后核对的制标步骤",
    "状态",
    "集合 ID",
    "集合版本",
    "Case ID 与修订",
    "成员代次 ID",
    "金标准 ID",
    "金标修订",
    "核验引用",
    "判定摘要",
    "签认回执 ID",
    "确认等级",
    "模型批次",
    "候选建议 ID",
    "独立校验状态",
    "独立稿提交 ID",
    "差异与处理",
  ],
  reviewRows,
);
console.log(
  "公开题稿校验完成，260 个选题位置，239 个母题，280 个复核单元，41 项意图覆盖，15 对易混题。",
);
