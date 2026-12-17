import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { validation } from "./validation.mjs";
import { assemble, inputs } from "./pack.mjs";

const load = (name) => JSON.parse(readFileSync(new URL(name, import.meta.url), "utf8"));
const pilot = assemble(inputs("A01"));
const { pkg, materials } = validation();
const cases = new Map([...pilot.cases, ...pkg.cases].map((c) => [c.external_id, c]));
const all = [...pilot.members, ...pkg.members];
test("沿用两个题源，验证组恰有 156 题 140 族，逐集补到 90/30/18/30", () => {
  assert.equal(cases.size, 156);
  assert.equal(new Set([...cases.values()].map((c) => c.family_id)).size, 140);
  assert.equal(all.length, 168);
  assert.equal(new Set(all.map((m) => m.set_key + "/" + m.external_id)).size, 168);
  for (const c of pilot.cases) assert.deepEqual(cases.get(c.external_id), c);
  for (const s of pkg.sets)
    assert.equal(all.filter((m) => m.set_key === s.set_key).length, s.plan.validation);
  assert.equal(
    new Set(all.filter((m) => m.set_key === "E01").map((m) => m.proposal.payload.expected.scene_id))
      .size,
    41,
  );
  assert(all.every((m) => m.partition === "validation" && m.exposure === "exposed"));
});
test("逐题对齐去向、等级、配对、题型、环境、材料与公开参考，所有建议保留待复核", () => {
  const topics = load("../../spec/cases/topics.json").topics.filter(
    (t) => t.proposed_partition === "validation",
  );
  const refs = new Set([
    ...materials.map((m) => m.ref),
    ...pilot.cases.flatMap((c) => c.provenance.material_refs),
    ...pilot.members.flatMap((m) => [
      ...m.environment.fixture_refs,
      m.environment.scope_ref,
      ...m.proposal.evidence_refs,
    ]),
  ]);
  for (const t of topics) {
    const c = cases.get(t.topic_id);
    assert(c);
    assert.notEqual(c.visible_input.question, t.question);
    assert.deepEqual(c.features, t.features);
    for (const target of t.memberships) {
      const m = all.find((m) => m.external_id === t.topic_id && m.set_key === target.set_code);
      assert(m);
      for (const k of ["stratum", "pair_id", "answer_type"]) assert.equal(m[k], target[k]);
      assert.equal(m.proposal.payload.method, target.method);
      if (!target.smoke) assert.equal(m.environment.review_level, target.target_level);
      assert(m.proposal.checks.every((x) => x.status === "pending"));
      for (const key of [
        ...c.provenance.material_refs,
        ...m.environment.fixture_refs,
        ...m.proposal.evidence_refs,
        m.environment.scope_ref,
      ].filter(Boolean))
        assert(refs.has(key), key);
      for (const event of m.script) assert(!JSON.stringify(c.visible_input).includes(event.value));
    }
  }
});
test("改时点对照保留各自的有效版本，迟到周报固定两个观察点", () => {
  const member = (id) => pkg.members.find((m) => m.external_id === id);
  const expected = (id) => member(id).proposal.payload.expected;
  assert.equal(expected("C025").relevant[0].version, 1);
  assert.equal(expected("C026").relevant[0].version, 2);
  assert.equal(expected("C027").relevant.length, 0);
  const weekly = pkg.members.find((m) => m.external_id === "C077" && m.set_key === "E04");
  assert.equal(new Set(weekly.proposal.payload.expected.facts.map((f) => f.as_of_ref)).size, 2);
  assert.equal(expected("C259").terminal, "missing_data");
});
test("漏题、复制公开示例或在题面写目标代码会中止装包", () => {
  for (const bad of [undefined, "SC-01", load("../../spec/cases/topics.json").topics[0].question]) {
    const q = load("validation.questions.json");
    q.items.C001 = bad;
    assert.throws(() => validation(q));
  }
});
