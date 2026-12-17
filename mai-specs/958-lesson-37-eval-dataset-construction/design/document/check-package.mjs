// 设计期检查包内一致性。素材真实性、工作区权限、历史版本和正式签认留给导入与复核流程。
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const web = createRequire(new URL("../../../../apps/web/package.json", import.meta.url));
const Ajv = web("ajv/dist/2020").default;
const ajv = new Ajv({ strict: true });
web("ajv-formats")(ajv);
const read = (file) =>
  JSON.parse(readFileSync(new URL("../../spec/" + file, import.meta.url), "utf8"));
const gold = "gold-expected-v1.schema.json";
ajv.addSchema(read("schema/" + gold), gold);
const schema = read("schema/offline-package-v1.schema.json");
const validate = ajv.compile(schema);
const example = read("schema/example-offline-package.json");
const normalize = (s) => s.normalize("NFKC").trim().replace(/\s+/gu, " ");

function unique(items, key) {
  const index = new Map();
  for (const item of items) {
    const id = key(item);
    assert(!index.has(id), "重复键 " + id);
    index.set(id, item);
  }
  return index;
}

function checkProposal(member, turns, method, version) {
  const { environment: env, proposal } = member;
  const { payload, evidence_refs: refs, checks } = proposal;
  assert.equal(payload.method, method);
  assert.equal(payload.method_version, version);
  for (const check of checks) assert(refs.includes(check.ref), check.ref);
  const x = payload.expected;
  assert.equal(x.answer_type, member.answer_type);
  assert.equal(x.pair_id, member.pair_id);
  for (const id of x.required_turn_ids ?? []) assert(turns.has(id), id);
  if (method === "run_search") {
    for (const ref of x.allowed_sources) assert(env.fixture_refs.includes(ref), ref);
    unique(x.required_facts, (f) => f.id);
    for (const fact of x.required_facts)
      for (const ref of fact.source_refs) assert(x.allowed_sources.includes(ref), ref);
  }
  if (method === "search_memory") {
    const key = (item) => JSON.stringify([item.item_id, item.version]);
    unique([...x.relevant, ...x.distractors, ...x.forbidden], key);
    const ranked = unique(x.relevant, key);
    const edges = new Map([...ranked.keys()].map((id) => [id, []]));
    const incoming = new Map([...ranked.keys()].map((id) => [id, 0]));
    for (const { higher, lower } of x.rank_before) {
      const a = key(higher),
        b = key(lower);
      assert(ranked.has(a) && ranked.has(b) && a !== b, "排序项必须来自不同的相关记忆");
      edges.get(a).push(b);
      incoming.set(b, incoming.get(b) + 1);
    }
    const queue = [...ranked.keys()].filter((id) => !incoming.get(id));
    for (const id of queue) {
      for (const next of edges.get(id)) {
        incoming.set(next, incoming.get(next) - 1);
        if (!incoming.get(next)) queue.push(next);
      }
    }
    assert.equal(queue.length, ranked.size, "记忆排序成环");
  }
  const snapshots = unique(env.snapshots ?? [], (s) => s.ref);
  for (const fact of x.facts ?? []) {
    assert(fact.as_of_ref === env.as_of_ref || snapshots.has(fact.as_of_ref), fact.as_of_ref);
    assert(refs.includes(fact.verification_ref), fact.verification_ref);
  }
}

function check(pkg) {
  assert(validate(pkg), JSON.stringify(validate.errors));
  const sets = unique(pkg.sets, (s) => s.set_key);
  unique(pkg.sets, (s) => normalize(s.name));
  for (const { plan } of sets.values()) {
    unique(plan.strata, (s) => normalize(s.label));
    assert.equal(plan.target, plan.validation + plan.test);
    assert.equal(
      plan.target,
      plan.strata.reduce((n, s) => n + s.target, 0),
    );
  }
  const cases = unique(pkg.cases, (c) => c.external_id);
  // 同句换身份或时点可以形成独立对照题，完整条件相同才按重复拦截。
  const conditions = new Map([...cases.keys()].map((id) => [id, new Set()]));
  for (const m of pkg.members) {
    const e = m.environment;
    conditions.get(m.external_id)?.add(JSON.stringify([e.scope_ref, e.as_of]));
  }
  unique(pkg.cases, ({ external_id, visible_input: v }) =>
    JSON.stringify([
      v.history.map((t) => [t.role, normalize(t.text)]),
      normalize(v.question),
      [...conditions.get(external_id)].sort(),
    ]),
  );
  const families = new Map();
  unique(pkg.members, (m) => JSON.stringify([m.set_key, m.external_id]));
  for (const m of pkg.members) {
    const set = sets.get(m.set_key);
    const c = cases.get(m.external_id);
    assert(set && c, "悬空成员 " + m.set_key + "/" + m.external_id);
    assert.equal(m.source_revision, c.source_revision);
    const turns = unique(c.visible_input.history, (t) => t.turn_id);
    const flags = c.features.environment;
    assert(!flags.includes("normal") || flags.length === 1);
    if (m.partition !== "unassigned") {
      if (families.has(c.family_id)) assert.equal(m.partition, families.get(c.family_id));
      families.set(c.family_id, m.partition);
    }
    const stratum = set.plan.strata.find((s) => s.label === m.stratum);
    assert(stratum, m.stratum);
    const { method, version } = set.invocation;
    assert.equal(m.answer_type, stratum.answer_type);
    assert.equal(method === "run_answer", Boolean(m.answer_type));
    if (m.pair_id) assert.equal(method, "route_intent");
    const env = m.environment;
    if (env.as_of_ref) assert(env.as_of);
    if (method === "search_memory") assert(env.retrieval && env.scope_ref && env.as_of);
    if (method === "run_search") assert(env.tool_budget);
    if (m.proposal) checkProposal(m, turns, method, version);
  }
  assert.equal(new Set(pkg.members.map((m) => m.set_key)).size, sets.size);
  assert.equal(new Set(pkg.members.map((m) => m.external_id)).size, cases.size);
}

// 本地只做包内检查和数量预览，不产生可提交的 Web 预检凭据。
function canonical(value) {
  if (Array.isArray(value)) return value.map(canonical);
  if (value && typeof value === "object")
    return Object.fromEntries(
      Object.keys(value)
        .sort()
        .map((k) => [k, canonical(value[k])]),
    );
  return value;
}
function summary(pkg) {
  check(pkg);
  return {
    content_digest: createHash("sha256")
      .update(JSON.stringify(canonical(pkg)))
      .digest("hex"),
    sets: pkg.sets.length,
    cases: pkg.cases.length,
    members: pkg.members.length,
    proposals: pkg.members.filter((m) => m.proposal).length,
    pending: pkg.members.length,
    confirmed: 0,
  };
}
if (process.argv.length > 2) {
  if (process.argv.length !== 4 || process.argv[2] !== "--file") {
    console.error("用法：node check-package.mjs [--file <离线包.json>]");
    process.exit(2);
  }
  try {
    const pkg = JSON.parse(readFileSync(process.argv[3], "utf8"));
    console.log(JSON.stringify(summary(pkg), null, 2));
  } catch (error) {
    // 不打印私有材料、原问题、授权信息或绝对路径。
    const issue = validate.errors?.[0];
    console.error(
      issue
        ? "不合规字段 " + (issue.instancePath || "/") + " · " + issue.keyword
        : error instanceof assert.AssertionError
          ? "请检查题源、成员、候选建议及跨行引用"
          : "请检查文件是否可读且为合法 JSON",
    );
    process.exitCode = 1;
  }
  process.exit(process.exitCode ?? 0);
}

const setV1 = read("schema/set-v1.schema.json").properties;
for (const field of ["name", "description", "purposes", "sampling_goal", "tags"]) {
  assert.deepEqual(schema.$defs.set.properties[field], setV1[field]);
}
const { topics } = read("cases/topics.json");
const features = ajv.compile(schema.$defs.features);
for (const t of topics) assert(features(t.features), t.topic_id);
const plans = read("benchmark-plans.json").map(({ code, ...rest }) => ({ set_key: code, ...rest }));
for (const set of example.sets)
  assert.deepEqual(
    set,
    plans.find((p) => p.set_key === set.set_key),
  );
check(example);
assert.equal(example.cases.length, 1);
const c080 = topics.find((t) => t.topic_id === "C080");
assert.equal(example.members.length, c080.memberships.length);
assert.equal(example.cases[0].external_id, c080.topic_id);
assert.equal(example.cases[0].visible_input.question, c080.question);
assert.deepEqual(example.cases[0].features, c080.features);
assert.doesNotMatch(JSON.stringify(example.cases[0].visible_input), /确认收入|79510\.35/);
const samples = read("schema/example-gold-expected.json");
for (const m of example.members) {
  assert.equal(m.partition, "validation");
  assert.equal(m.exposure, "exposed");
  assert(m.proposal.checks.every((c) => c.status === "pending"));
  const target = c080.memberships.find((t) => t.set_code === m.set_key);
  assert.equal(m.stratum, target.stratum);
  assert.equal(m.environment.tool_budget, target.tool_budget);
  assert.equal(m.pair_id, target.pair_id);
  assert.equal(m.answer_type, target.answer_type);
  assert.deepEqual(
    m.proposal.payload,
    samples.find((s) => s.topic_id === "C080" && s.payload.method === target.method).payload,
  );
}
for (const [source_kind, ref] of [
  ["manual", "authoring_ref"],
  ["import", "upstream_ref"],
]) {
  const pkg = structuredClone(example);
  Object.assign(pkg.cases[0], {
    source_kind,
    provenance: { [ref]: "demo", material_refs: ["demo"] },
  });
  for (const member of pkg.members) delete member.proposal;
  check(pkg);
}

// 用 C023 的公开样例覆盖第四种调用形态。
const memory = structuredClone(example);
memory.sets = plans.filter((p) => p.set_key === "E02");
const topic = topics.find((t) => t.topic_id === "C023");
const target = topic.memberships.find((t) => t.set_code === "E02");
Object.assign(memory.cases[0], {
  external_id: topic.topic_id,
  family_id: topic.family_id,
  origin: topic.planned_source,
  features: topic.features,
  visible_input: { question: topic.question, history: [] },
  provenance: {
    batch_id: "demo-batch",
    model: "教学占位模型",
    prompt_version: "demo-v1",
    material_refs: ["M23"],
  },
});
memory.members = [
  {
    set_key: target.set_code,
    external_id: topic.topic_id,
    source_revision: 1,
    stratum: target.stratum,
    partition: "validation",
    exposure: "exposed",
    environment: {
      fixture_refs: ["M23"],
      scope_ref: "T1-W1-U1",
      as_of: "2026-12-15T00:00:00+08:00",
      retrieval: { query: "会员留存", memory_types: ["analytical_heuristic"], k: 3 },
    },
    script: [],
    proposal: {
      payload: samples.find((s) => s.topic_id === "C023" && s.payload.method === target.method)
        .payload,
      evidence_refs: ["M23"],
      checks: [{ kind: "memory", status: "pending", ref: "M23" }],
    },
  },
];
check(memory);

const otherScope = structuredClone(memory);
otherScope.cases.push({ ...otherScope.cases[0], external_id: "other-identity" });
otherScope.members.push({
  ...otherScope.members[0],
  external_id: "other-identity",
  environment: { ...otherScope.members[0].environment, scope_ref: "T1-W1-U2" },
});
delete otherScope.members[1].proposal;
check(otherScope);
assert.equal(summary(example).pending, 3);
assert.equal(summary(example).confirmed, 0);
assert.equal(
  summary(example).content_digest,
  summary(Object.fromEntries(Object.entries(example).reverse())).content_digest,
);

let rejected = 0;
function reject(mutate, base = example) {
  const pkg = structuredClone(base);
  mutate(pkg, pkg.cases[0], ...pkg.members);
  assert.throws(() => check(pkg), assert.AssertionError, "误放行 " + mutate);
  rejected++;
}
reject((p) => (p.tenant_id = "tenant"));
reject((p) => (p.workspace_id = "workspace"));
reject((p) => (p.created_by = "operator"));
reject((p) => (p.package_revision = 0));
reject((_, c) => (c.source_kind = "run"));
reject((_, c) => (c.run_id = "run"));
reject((_, c) => (c.case_id = "internal"));
reject((_, c) => delete c.provenance.batch_id);
reject((_, c) => (c.provenance.material_refs = []));
reject((_, c) => (c.visible_input.expected = "answer"));
reject((_, c) => (c.visible_input.history[0].role = "system"));
reject((_, c) => (c.features.environment = ["normal", "missing"]));
reject((_, c) => (c.features.observed = {}));
reject((p, c) => p.cases.push({ ...c, external_id: "copy" }));
reject((p, _, m) => p.members.push({ ...m, exposure: "unknown" }));
reject((p) => p.sets[0].plan.target++);
reject((_, c, m) => m.source_revision++);
reject((_, c, m) => (m.set_key = "missing"));
reject((_, c, m) => (m.stratum = "missing"));
reject((_, c, m) => (m.partition = "test"));
reject((_, c, m) => Object.assign(m, { partition: "test", exposure: "clear" }));
reject((_, c, m) => (m.level = "Gold"));
reject((_, c, m) => (m.proposal.review_id = "approved"));
reject((_, c, m) => (m.proposal.checks[0].status = "Gold"));
reject((_, c, m) => (m.proposal.payload.expected.required_turn_ids = ["missing"]));
reject((_, c, m, s) => (m.proposal = s.proposal));
reject((_, c, m, s) => (s.environment.fixture_refs = ["other"]));
reject((_, c, m, s) => (s.proposal.payload.expected.required_facts[0].source_refs = ["other"]));
reject((_, c, m, s, a) => (a.answer_type = "plain"));
reject((_, c, m, s, a) => (a.proposal.payload.expected.facts[0].verification_ref = "missing"));
reject((_, c, m, s, a) => (a.proposal.payload.expected.facts[0].as_of_ref = "missing"));
reject((_, c, m) => delete m.environment.retrieval, memory);
reject((_, c, m) => (m.proposal.payload.expected.rank_before[0].lower.item_id = "missing"), memory);
reject((p) => {
  p.members[1].environment.scope_ref = p.members[0].environment.scope_ref;
}, otherScope);
reject((_, c, m) => {
  m.proposal.payload.expected.rank_before[0].lower.item_id = "M23d";
}, memory);
reject((_, c, m) => {
  const ranks = m.proposal.payload.expected.rank_before;
  ranks.push({ higher: ranks[0].lower, lower: ranks[0].higher });
}, memory);
console.log(
  "离线包检查通过。C080 一题三成员，另验 C023、三种离线来源及 " +
    topics.length +
    " 条选题特征，拒绝 " +
    rejected +
    " 个反例。",
);
