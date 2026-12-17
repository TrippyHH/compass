import assert from "node:assert/strict";
import test from "node:test";
import { assemble, inputs, taskCards } from "./pack.mjs";

const example = inputs("A01");

test("首批在 A01 限定 7 题 8 个成员，C080 共享一题，待复核", () => {
  const pkg = assemble(example);
  assert.deepEqual(
    pkg.cases.map((c) => c.external_id),
    ["C008", "C009", "C021", "C028", "C049", "C076", "C080"],
  );
  assert.equal(pkg.members.length, 8);
  assert.deepEqual(
    pkg.sets.map((s) => pkg.members.filter((m) => m.set_key === s.set_key).length),
    [2, 2, 1, 3],
  );
  assert.deepEqual(
    pkg.members.filter((m) => m.external_id === "C080").map((m) => m.set_key),
    ["E03", "E04"],
  );
  assert.deepEqual(pkg.cases[0].visible_input.history, pkg.cases[1].visible_input.history);
  assert.equal(new Set(pkg.members.map((m) => m.proposal.proposer_ref)).size, 8);
  for (const member of pkg.members) {
    assert.equal(member.partition, "validation");
    assert.equal(member.exposure, "exposed");
    assert.deepEqual(
      member.proposal.checks.map((c) => c.status),
      ["pending"],
    );
  }
});

test("六组任务卡仅暴露最小出题条件", () => {
  const data = structuredClone(example);
  data.recipe.cards[0].slots[0].expected = "SENSITIVE";
  data.recipe.cards[0].hidden = "SENSITIVE";
  const lines = taskCards(data);
  assert.doesNotMatch(
    lines,
    /SENSITIVE|scope_ref|scene_id|exposure|review_wave|expected|SC-0[12]|R2-080/u,
  );
  const cards = lines
    .trim()
    .split("\n")
    .map((line) => JSON.parse(line));
  assert.equal(cards.length, 6);
  assert.equal(cards.flatMap((c) => c.slots).length, 7);
  const visible = JSON.stringify(assemble(data).cases.map((c) => c.visible_input));
  assert.doesNotMatch(visible, /79,?510|M28a|青松|R2-080|SC-0[12]|C0\d\d|proposer_ref/u);
});

test("拒绝范围外的批次和跳转路径", () => {
  for (const id of ["C01", "../A01", "A00", ""]) assert.throws(() => inputs(id));
});

const invalid = [
  ["缺题", (x) => x.questions.items.pop()],
  ["重复槽位", (x) => x.questions.items.push(x.questions.items[0])],
  ["未登记的材料", (x) => x.questions.items[0].material_refs.push("other")],
  ["题面附带答案", (x) => (x.questions.items[0].expected = {})],
  ["题面包含未来选择", (x) => (x.questions.items.at(-1).question += "确认收入")],
  ["题面泄露意图代码", (x) => (x.questions.items[0].question += "SC-01")],
  ["沿用失效建议", (x) => (x.questions.items[1].question += "嗯")],
  ["过早加入 B 阶段成员", (x) => (x.recipe.bindings.at(-1).reviews.E01 = {})],
  ["遗漏候选", (x) => x.proposals.items.pop()],
  ["额外建议", (x) => x.proposals.items.push({ slot: "g", method: "route_intent" })],
  ["建议伪签认", (x) => (x.proposals.items[0].review_id = "accepted")],
  ["范围外的搜索来源", (x) => x.proposals.items.at(-2).expected.allowed_sources.push("other")],
  [
    "未登记的核算依据",
    (x) => (x.proposals.items.at(-1).expected.facts[0].verification_ref = "other"),
  ],
];
for (const [label, mutate] of invalid) {
  test("拦截" + label, () => {
    const x = structuredClone(example);
    mutate(x);
    assert.throws(() => assemble(x), assert.AssertionError);
  });
}
