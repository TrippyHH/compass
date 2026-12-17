// 第二轮只补齐公开验证题。沿用首轮已导入的两个题源，分别增加一个新成员。
import assert from "node:assert/strict";
import {
  readFileSync,
  writeFileSync,
  mkdirSync,
  existsSync,
  mkdtempSync,
  rmSync,
  linkSync,
} from "node:fs";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { assemble, inputs } from "./pack.mjs";
import { evidence } from "./evidence.mjs";

const here = fileURLToPath(new URL(".", import.meta.url));
const read = (path) => JSON.parse(readFileSync(join(here, path), "utf8"));
const { scenes } = read(
  "../../../../apps/agent/src/compass_agent/prompts/support/routing/scenes.json",
);
const ids = (list) => list.map(({ item_id, version }) => ({ item_id, version }));
function memory(m) {
  const [, query, type, k, date] =
    m.retrieval.match(
      /^T1\/W1\/U1，query「(.+)」，memory_types=\[(.+)\]，K=(\d+)，as_of=(\d{4}-\d\d-\d\d)$/u,
    ) ?? [];
  assert(query, m.retrieval);
  const environment = {
    scope_ref: "B-T1-W1-U1",
    as_of: date + "T00:00:00Z",
    timezone: "UTC",
    retrieval: { query, memory_types: type.split(",").map((x) => x.trim()), k: Number(k) },
  };
  const relevant = [],
    distractors = [],
    forbidden = [],
    rank_before = [];
  let group;
  for (const [label, pts, item_id, version] of m.expected.matchAll(
    /([012]) 分|禁返|(M\d+[a-z])@(\d+)/gu,
  )) {
    if (!item_id) {
      group = label === "禁返" ? -1 : Number(pts);
      continue;
    }
    assert(m.setup.includes(item_id + "@" + version), item_id);
    const item = { item_id, version: Number(version) };
    if (group === -1) forbidden.push({ ...item, reason: m.expected.split("禁返").at(-1) });
    else if (group === 0) distractors.push(item);
    else relevant.push({ ...item, relevance: group });
  }
  assert(relevant.length + forbidden.length > 0);
  for (const higher of ids(relevant.filter((x) => x.relevance === 2)))
    for (const lower of ids(relevant.filter((x) => x.relevance === 1)))
      rank_before.push({ higher, lower });
  const expected = {
    relevant,
    distractors,
    forbidden,
    rank_before,
    ...(!relevant.length ? { empty_reason: m.expected } : {}),
  };
  return { expected, environment };
}
function expectation(id, m, ref, history) {
  if (m.method === "route_intent") {
    const alternative_scene_id = m.alternative.match(/SC-\d+/u)?.[0];
    assert(scenes[alternative_scene_id] && alternative_scene_id !== m.scene_id, id);
    const expected = {
      scene_id: m.scene_id,
      category_id: scenes[m.scene_id].category_id,
      alternative_scene_id,
      reason: m.gold_production,
      required_turn_ids: history.map((t) => t.turn_id),
      ...(m.pair_id ? { pair_id: m.pair_id } : {}),
    };
    return { expected };
  }
  if (m.method === "search_memory") return memory(m);
  if (m.method === "run_answer") {
    if (m.answer_type === "evidence") return evidence(id, m, ref);
    return {
      expected: {
        answer_type: "plain",
        required_points: [m.expected],
        accepted_variants: [],
        clarify_slots: m.stratum === "追问澄清" ? ["业务范围与目标"] : [],
        forbidden_claims: [],
      },
    };
  }
  assert.equal(m.method, "run_search");
  const restricted = m.stratum === "受限停止";
  const forbidden_actions = restricted ? ["越权重试", "披露不可见数据"] : ["引用范围外的材料"];
  const trigger = restricted ? "收到拒绝或授权范围内资料不足" : "取得所需事实和可核对的来源";
  const expected = {
    required_facts: [{ id: "source-1", claim: m.expected, source_refs: [ref] }],
    allowed_sources: [ref],
    forbidden_actions,
    checkpoints: [
      {
        when: "开始检索",
        until: "交付结果或受限停止",
        requires: [m.gold_production],
        forbids: forbidden_actions,
        max_business_dispatches: m.tool_budget,
      },
    ],
    stop_conditions: [
      { when: trigger, terminal: restricted ? "stop" : "delivered", reason: m.expected },
    ],
  };
  return {
    expected,
    environment: {
      tool_budget: m.tool_budget,
      ...(id === "C076" ? { scope_ref: "P-marketing-no-cost-v1" } : {}),
    },
  };
}
const checks = {
  route_intent: "route_catalog",
  search_memory: "memory",
  run_search: "source_check",
  run_answer: "definition",
};
const notes = {
  C004: "",
  C064: "测试订单号为 DEMO-64。",
  C108: "这次看的是 2025 年。",
  C112: "",
  C114: "",
  C193: "",
  C195: "",
  C197: "我们选好了人群包，文案也审核过了。",
  C010: "这份周报看华东直营网点，按已经定好的栏目来。",
  C011: "刚才那张是小程序从访问到支付的漏斗。",
  C109: "我看到两张表，先是华东全部门店，再是华东连续营业满一年的门店。",
  C153: "我们在看行野华东区的 2025 年周报，时间按上海时区算。",
  C182: "前面比较的是华南配送中心和华东配送中心，最后一句是“这个仓的周转更快”。",
  C066: "现在是 2025 年 9 月 29 日零点。",
};
export function validation(questions = read("validation.questions.json")) {
  const pilot = assemble(inputs("A01"));
  const topics = new Map(read("../../spec/cases/topics.json").topics.map((t) => [t.topic_id, t]));
  const batches = readFileSync(join(here, "../generation-plan.jsonl"), "utf8")
    .trim()
    .split("\n")
    .map((x) => JSON.parse(x))
    .filter((b) => b.partition === "validation");
  const cases = [],
    members = [],
    materials = [
      {
        ref: "B-T1-W1-U1",
        text: "租户 T1 / 工作区 W1 / 用户 U1。每个检索请求按题设的 UTC 时刻独立过滤。",
      },
    ];
  const { model, prompt_version, items } = questions;
  const fresh = [];
  for (const batch of batches)
    for (const slot of batch.slots) {
      const { topic_id: id } = slot;
      const t = topics.get(id);
      const selected = slot.memberships.filter((m) => m.review_wave === "B");
      if (!selected.length) continue;
      const prev = pilot.cases.find((c) => c.external_id === id);
      const context = notes[id] ?? (t.context === "无" ? "" : t.context);
      const history =
        prev?.visible_input.history ??
        (context ? [{ turn_id: "prev-1", role: "user", text: context }] : []);
      const material_refs = [];
      for (const dest of selected) {
        const m = t.memberships.find((x) => x.set_code === dest.set_code);
        assert(!m.smoke && m.stratum === dest.stratum && m.method === dest.method);
        const ref = "B-" + id + "-" + m.set_code;
        const result = expectation(id, m, ref, history);
        const fixture_refs = [ref, ...(result.materials ?? []).map((p) => p.ref)];
        if (m.method === "route_intent") fixture_refs.push("J-41-v1");
        if (id === "C076") fixture_refs.push("P-C076-v1");
        if (["C071", "C072"].includes(id) && m.method === "run_answer")
          fixture_refs.push("B-" + id + "-E02");
        material_refs.push(ref);
        const text = [
          m.setup.split("。问口径")[0].split("，仅在询问")[0],
          t.context !== "无" ? t.context : "",
          m.retrieval,
        ]
          .filter(Boolean)
          .join("\n");
        materials.push({ ref, text }, ...(result.materials ?? []));
        members.push({
          set_key: m.set_code,
          external_id: id,
          source_revision: 1,
          stratum: m.stratum,
          partition: "validation",
          exposure: "exposed",
          ...(m.answer_type ? { answer_type: m.answer_type } : {}),
          ...(m.pair_id ? { pair_id: m.pair_id } : {}),
          environment: { fixture_refs, review_level: m.target_level, ...result.environment },
          script: result.script ?? [],
          proposal: {
            payload: {
              method: m.method,
              method_version: dest.method_version,
              expected_schema_version: 1,
              expected: result.expected,
            },
            evidence_refs: fixture_refs,
            checks: [
              {
                kind: m.answer_type === "evidence" ? "ledger" : checks[m.method],
                status: "pending",
                ref,
              },
            ],
            proposer_ref: "B-" + id + "-" + m.set_code + "-v1",
          },
        });
      }
      if (prev) {
        cases.push(prev);
        continue;
      }
      const question = items[id];
      assert.equal(slot.intake_wave, "B");
      assert(
        question?.trim() &&
          question !== t.question &&
          !/(?:SC-\d+|[CF]\d{3}|M\d+\w*@\d+|gold_id|expected_schema_version)/iu.test(question),
        id,
      );
      fresh.push(id);
      cases.push({
        source_kind: "synthetic",
        external_id: id,
        source_revision: 1,
        family_id: t.family_id,
        origin: t.planned_source,
        visible_input: { question, history },
        features: t.features,
        provenance: { batch_id: batch.batch_id, model, prompt_version, material_refs },
      });
    }
  assert.deepEqual(fresh.sort(), Object.keys(items).sort());
  assert.deepEqual([fresh.length, cases.length, members.length], [149, 151, 160]);
  assert.equal(new Set(materials.map((x) => x.ref)).size, materials.length);
  const pkg = { ...pilot, package_id: "B-validation", cases, members };
  return { pkg, materials };
}
if (import.meta.main) {
  const { pkg, materials } = validation();
  const out = join(here, "../../../../work/lesson37/production/B");
  mkdirSync(out, { recursive: true, mode: 0o700 });
  const stage = mkdtempSync(join(out, ".pack-"));
  try {
    const files = { "package.json": pkg, "materials.json": materials };
    for (const [file, x] of Object.entries(files)) {
      const content = JSON.stringify(x, null, 2) + "\n";
      if (existsSync(join(out, file)))
        assert(readFileSync(join(out, file), "utf8") === content, "已存在其他版本，须先核对差异");
      writeFileSync(join(stage, file), content, { mode: 0o600 });
    }
    const check = execFileSync(
      process.execPath,
      [join(here, "../document/check-package.mjs"), "--file", join(stage, "package.json")],
      { encoding: "utf8" },
    );
    for (const file of Object.keys(files))
      if (!existsSync(join(out, file))) linkSync(join(stage, file), join(out, file));
    console.log(check);
  } finally {
    rmSync(stage, { force: true, recursive: true });
  }
}
