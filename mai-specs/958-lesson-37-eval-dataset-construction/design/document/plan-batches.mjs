// 仅从公开题稿派生分片规格。运行时不访问模型、业务库或私有测试材料。
import assert from "node:assert/strict";
import { readFileSync, writeFileSync } from "node:fs";

const read = (name) =>
  JSON.parse(readFileSync(new URL("../../spec/" + name, import.meta.url), "utf8"));
const { topics } = read("cases/topics.json");
const plans = read("benchmark-plans.json");
const output = new URL("../generation-plan.jsonl", import.meta.url);
const waves = ["A", "B", "C"];
const limit = 10;
const count = (rows, predicate) => rows.filter(predicate).length;
const sources = new Map([
  ["语义层参数化", 56],
  ["专家与历史分析资产", 81],
  ["内测与获准业务运行", 28],
  ["种子受控扩增", 53],
  ["规则与环境", 42],
]);
const groups = new Map();
const pairs = new Map();

// 逐项选取覆盖要求。严禁整行传递题面、题设或候选答案。
for (const t of topics) {
  const { topic_id, family_id, planned_source, proposed_partition, memberships } = t;
  assert.match(topic_id, /^C\d{3}$/u);
  assert.match(family_id, /^F\d{3}$/u);
  assert.equal(t.blind_eligible, false, topic_id);
  assert.ok(["test", "validation"].includes(proposed_partition), topic_id);
  assert.ok(sources.has(planned_source), topic_id);
  assert.ok(memberships.length > 0, topic_id);
  assert.equal(new Set(memberships.map((m) => m.set_code)).size, memberships.length, topic_id);
  const test = proposed_partition === "test";
  const { scene, domain, difficulty, memory_dependency, environment, risk } = t.features;
  assert.match(difficulty, /^L[1-4]$/u);
  for (const tag of [scene, domain, memory_dependency, ...environment, ...risk])
    assert.match(tag, /^[a-z_]+$/u);
  const slot = {
    topic_id,
    family_id,
    intake_wave: test ? "C" : memberships.some((m) => m.smoke) ? "A" : "B",
    planned_source,
    features: { scene, domain, difficulty, memory_dependency, environment, risk },
    memberships: memberships.map((m) => {
      const { set_code, method, stratum, target_level, smoke } = m;
      const plan = plans.find((p) => p.code === set_code);
      assert.equal(method, plan.invocation.method, topic_id);
      const layer = plan.plan.strata.find((l) => l.label === stratum);
      assert.ok(layer, topic_id);
      assert.equal(m.answer_type, layer.answer_type, topic_id);
      assert.equal(typeof smoke, "boolean", topic_id);
      assert.ok(["Silver", "Gold"].includes(target_level), topic_id);
      if (test) assert.ok(!smoke && target_level === "Gold", topic_id);
      const goal = {
        set_code,
        method,
        method_version: plan.invocation.version,
        stratum,
        target_level,
        review_wave: test ? "C" : smoke ? "A" : "B",
      };
      if (set_code === "E01") {
        assert.match(m.scene_id, /^SC-\d{2}$/u);
        goal.target_scene_id = m.scene_id;
        if (stratum === "相近意图") {
          assert.match(m.pair_id, /^P\d{2}$/u);
          goal.pair_id = m.pair_id;
          const pair = pairs.get(m.pair_id) ?? [];
          pair.push({ family_id, scene_id: m.scene_id });
          pairs.set(m.pair_id, pair);
        }
      }
      if (layer.answer_type) goal.answer_type = layer.answer_type;
      return goal;
    }),
  };
  const family = groups.get(family_id) ?? { family_id, partition: proposed_partition, slots: [] };
  assert.equal(family.partition, proposed_partition, family_id + " 跨组");
  family.slots.push(slot);
  groups.set(family_id, family);
}

const batches = [];
for (const wave of waves) {
  // 以全族最早的取题阶段决定生成批次，仍按每个题位与成员自己的阶段入库和复核。
  const families = [...groups.values()]
    .filter((g) => g.slots.map((s) => s.intake_wave).sort()[0] === wave)
    .sort(
      (a, b) =>
        b.slots.length - a.slots.length ||
        Number(a.family_id.slice(1)) - Number(b.family_id.slice(1)),
    );
  const slices = [];
  for (const family of families) {
    assert.ok(family.slots.length <= limit, family.family_id);
    let slice = slices.find((row) => row.slots.length + family.slots.length <= limit);
    if (!slice) {
      slice = {
        schema_version: 1,
        batch_id: wave + String(slices.length + 1).padStart(2, "0"),
        partition: family.partition,
        replace_family: wave === "C",
        slots: [],
      };
      slices.push(slice);
    }
    assert.equal(slice.partition, family.partition);
    slice.slots.push(
      ...family.slots.sort((a, b) => Number(a.topic_id.slice(1)) - Number(b.topic_id.slice(1))),
    );
  }
  batches.push(...slices);
}

const slots = batches.flatMap((row) => row.slots);
const goals = slots.flatMap((s) => s.memberships);
assert.equal(slots.length, 260);
assert.equal(new Set(slots.map((s) => s.topic_id)).size, 260);
assert.equal(groups.size, 239);
assert.equal(
  count([...groups.values()], (g) => g.partition === "test"),
  99,
);
assert.equal(goals.length, 280);
assert.deepEqual(
  waves.map((w) => count(batches, (row) => row.batch_id[0] === w)),
  [1, 15, 11],
);
assert.deepEqual(
  waves.map((w) => count(slots, (s) => s.intake_wave === w)),
  [7, 149, 104],
);
assert.deepEqual(
  waves.map((w) => count(goals, (m) => m.review_wave === w)),
  [8, 160, 112],
);
for (const [source, n] of sources)
  assert.equal(
    count(slots, (s) => s.planned_source === source),
    n,
    source,
  );
for (const { code, plan } of plans) {
  const members = goals.filter((m) => m.set_code === code);
  assert.equal(members.length, plan.target, code);
  assert.equal(
    count(members, (m) => m.review_wave === "C"),
    plan.test,
    code,
  );
  assert.equal(
    count(members, (m) => m.review_wave !== "C"),
    plan.validation,
    code,
  );
  for (const layer of plan.strata)
    assert.equal(
      count(members, (m) => m.stratum === layer.label),
      layer.target,
      layer.label,
    );
}
const coverage = plans.find((p) => p.code === "E01").plan.coverage;
assert.equal(pairs.size, coverage.contrast_pairs);
for (const [id, pair] of pairs) {
  assert.equal(pair.length, 2, id);
  assert.equal(pair[0].family_id, pair[1].family_id, id);
  assert.notEqual(pair[0].scene_id, pair[1].scene_id, id);
}
const routes = goals.filter((m) => m.set_code === "E01");
const targets = new Set(routes.map((m) => m.target_scene_id));
assert.equal(targets.size, coverage.secondary_scenes);
for (const target of targets) {
  const positive = routes.filter((m) => m.target_scene_id === target);
  assert.ok(positive.length >= coverage.minimum_per_scene, target);
  const basic = positive.filter((m) => m.stratum === "基础意图");
  assert.equal(
    count(basic, (m) => m.review_wave === "C"),
    coverage.basic_per_scene.test,
    target,
  );
  assert.equal(
    count(basic, (m) => m.review_wave !== "C"),
    coverage.basic_per_scene.validation,
    target,
  );
}
const body = batches.map((row) => JSON.stringify(row) + "\n").join("");
const args = process.argv.slice(2);
if (args.length) {
  assert.deepEqual(args, ["--check"]);
  assert.ok(
    readFileSync(output, "utf8") === body,
    "分批规格与题稿或计划不一致，请重新生成并核对变动。",
  );
} else {
  writeFileSync(output, body);
}
console.log(
  "分批规格核对完成，" +
    batches.length +
    " 批，" +
    groups.size +
    " 族，" +
    slots.length +
    " 个题位，" +
    goals.length +
    " 个去向。",
);
