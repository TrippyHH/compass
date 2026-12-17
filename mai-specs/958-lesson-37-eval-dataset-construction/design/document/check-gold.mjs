// 仅验证公开设计样例和确认正文。工作区的身份、签认与版本绑定由实施阶段验证。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const web = createRequire(new URL("../../../../apps/web/package.json", import.meta.url));
const Ajv = web("ajv/dist/2020").default;
const read = (file) => readFileSync(new URL("../../spec/" + file, import.meta.url), "utf8");
const schema = JSON.parse(read("schema/gold-expected-v1.schema.json"));
const examples = JSON.parse(read("schema/example-gold-expected.json"));
const { topics } = JSON.parse(read("cases/topics.json"));
const validate = new Ajv({ strict: true }).compile(schema);
const byKey = new Map();
for (const { topic_id, payload } of examples) {
  const key = topic_id + "/" + payload.method;
  assert(!byKey.has(key), key);
  assert(validate(payload), key + JSON.stringify(validate.errors));
  byKey.set(key, payload);
  if (payload.method === "manual") continue;
  const topic = topics.find((t) => t.topic_id === topic_id);
  const member = topic?.memberships.find((m) => m.method === payload.method);
  assert(member, key);
  assert.equal(payload.expected.answer_type, member.answer_type);
  assert.equal(payload.expected.scene_id, member.scene_id);
  assert.equal(payload.expected.pair_id, member.pair_id);
}
assert.equal(byKey.size, 8);
assert.deepEqual(
  new Set(examples.map((x) => x.payload.method)),
  new Set(schema.properties.method.enum),
);
const t2 = JSON.parse(read("SET_SCHEMA.md").split("```json\n")[1].split("\n```")[0]);
const body = Object.fromEntries(schema.required.map((k) => [k, t2[k]]));
assert(validate(body), JSON.stringify(validate.errors));
assert.equal(body.expected.facts[0].value, "38620.00");
assert.equal(byKey.get("C080/run_answer").expected.facts[0].value, "79510.35");

let rejected = 0;
function reject(key, mutate) {
  const payload = structuredClone(byKey.get(key));
  mutate(payload.expected, payload);
  assert(!validate(payload), "误放行 " + key + " " + mutate);
  rejected++;
}
reject("C080/route_intent", (x) => delete x.required_turn_ids);
reject("C080/route_intent", (x) => (x.confidence = "Gold"));
reject("C080/route_intent", (_, p) => (p.method = "search_memory"));
reject("C028/search_memory", (x) => delete x.empty_reason);
reject("C028/search_memory", (x) => (x.relevant = null));
reject("C023/search_memory", (x) => (x.relevant[0].relevance = 0));
reject("C023/search_memory", (x) => delete x.rank_before[0].higher.version);
reject("C080/run_search", (x) => (x.stop_conditions = []));
reject("C080/run_search", (x) => (x.checkpoints[0].max_business_dispatches = -1));
reject("C049/run_answer", (x) => (x.required_points = []));
reject("C080/run_answer", (x) => delete x.facts[0].verification_ref);
reject("C080/run_answer", (x) => (x.facts[0].value = "79510.3"));
reject("C080/run_answer", (x) =>
  Object.assign(x.facts[0], { kind: "ratio", numerator: "1", denominator: "0" }),
);
reject("C076/run_answer", (x) => (x.facts = byKey.get("C080/run_answer").expected.facts));
reject("custom/manual", (x) => (x.required_points = []));
console.log(
  "通过金标准正文与题稿检查，样例 " +
    byKey.size +
    " 份，另含 T2，拒绝不合格正文 " +
    rejected +
    " 份。",
);
