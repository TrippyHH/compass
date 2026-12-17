// 将经授权的制题配置和模型返回结果分开处理。仅派生验证组草稿，不签认、不写数据库。
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import {
  existsSync,
  linkSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const here = fileURLToPath(new URL(".", import.meta.url));
const path = (file) => join(here, file);
const read = (file) => JSON.parse(readFileSync(path(file), "utf8"));
const hash = (x) => createHash("sha256").update(JSON.stringify(x)).digest("hex");
const pretty = (x) => JSON.stringify(x, null, 2) + "\n";
const jsonl = (rows) => rows.map((x) => JSON.stringify(x) + "\n").join("");
const equalKeys = (a, b, label) => assert.deepEqual([...a].sort(), [...b].sort(), label);
const nonempty = (s) => typeof s === "string" && Boolean(s.trim());

function index(rows, key, label) {
  const map = new Map();
  for (const row of rows) {
    const id = key(row);
    assert(nonempty(id) && !map.has(id), label + "缺号或重复");
    map.set(id, row);
  }
  return map;
}

function configuration(id) {
  assert.match(id, /^[AB]\d{2}$/u, "仅支持公开验证批次");
  const batch = readFileSync(path("../generation-plan.jsonl"), "utf8")
    .trim()
    .split("\n")
    .map((row) => JSON.parse(row))
    .find((x) => x.batch_id === id);
  assert(
    batch && batch.partition === "validation" && batch.replace_family === false,
    "缺少验证批次",
  );
  const recipe = read(id + ".json");
  assert.equal(recipe.batch_id, id);
  assert.equal(recipe.wave, id[0]);
  return { batch, recipe };
}

// 制题前仅导出处于本轮范围的素材与问法要求。将角色映射、判据、检查引用留给制题端。
export function taskCards({ batch, recipe }) {
  const current = batch.slots.filter((row) => row.intake_wave === recipe.wave);
  const slots = index(recipe.bindings, (row) => row.slot, "题位映射");
  equalKeys(
    current.map((row) => row.topic_id),
    recipe.bindings.map((row) => row.topic_id),
    "新增题位不符",
  );
  const keys = recipe.cards.flatMap((card) => card.slots.map((item) => item.slot));
  equalKeys(slots.keys(), keys, "任务卡与槽位不一致");
  const result = recipe.cards.map(({ context, material_refs, slots }) => ({
    task: recipe.task,
    context,
    material_refs,
    slots: slots.map(({ slot, request }) => ({ slot, request })),
  }));
  return jsonl(result);
}

export function inputs(id) {
  return {
    ...configuration(id),
    questions: read(id + ".questions.json"),
    proposals: read(id + ".proposals.json"),
    plans: read("../../spec/benchmark-plans.json"),
  };
}

export function assemble({ batch, recipe, questions, proposals, plans }) {
  assert.equal(batch.partition, "validation");
  assert.equal(recipe.wave, batch.batch_id[0]);
  assert.equal(recipe.prompt_version, questions.prompt_version);
  assert.equal(recipe.proposal_version, proposals.prompt_version);
  assert(nonempty(questions.model) && nonempty(proposals.model));
  const selected = batch.slots.filter((row) => row.intake_wave === recipe.wave);
  const plan = index(selected, (row) => row.topic_id, "题位");
  const bindings = index(recipe.bindings, (row) => row.slot, "映射");
  const cards = index(
    recipe.cards.flatMap((card) => card.slots.map(({ slot }) => ({ slot, card }))),
    (row) => row.slot,
    "出题卡",
  );
  const generated = index(questions.items, (row) => row.slot, "题面");
  const suggestions = index(proposals.items, (row) => row.slot + "/" + row.method, "建议");
  equalKeys(bindings.keys(), cards.keys(), "任务卡与槽位不一致");
  equalKeys(bindings.keys(), generated.keys(), "题面与槽位不一致");
  equalKeys(
    plan.keys(),
    recipe.bindings.map((row) => row.topic_id),
    "新增题位不符",
  );
  const cases = [],
    members = [];
  for (const {
    slot,
    topic_id,
    source_revision,
    environment,
    script = [],
    reviews,
  } of bindings.values()) {
    const t = plan.get(topic_id);
    const q = generated.get(slot);
    const { card } = cards.get(slot);
    const { question, history, features, material_refs } = q;
    equalKeys(
      Object.keys(q),
      ["slot", "question", "history", "features", "material_refs", "variation"],
      "题面字段错误 " + slot,
    );
    assert(nonempty(question) && nonempty(q.variation), "题面缺项 " + slot);
    assert.deepEqual(features, t.features, "请复核特征变化 " + slot);
    equalKeys(material_refs, card.material_refs, "素材需与出题卡一致 " + slot);
    const visible_input = { question, history };
    const text = [question, ...history.map((h) => h.text)].join(" ").normalize("NFKC");
    assert(
      !/(?:SC-\d+|[CF]\d{3}|M\d+\w*@\d+|gold_id|expected_schema_version)/iu.test(text),
      "题面含内部标识 " + slot,
    );
    for (const event of script) assert(!text.includes(event.value), "题面含未来事件 " + slot);
    cases.push({
      source_kind: "synthetic",
      external_id: topic_id,
      source_revision,
      family_id: t.family_id,
      origin: t.planned_source,
      visible_input,
      features,
      provenance: {
        batch_id: batch.batch_id,
        model: questions.model,
        prompt_version: questions.prompt_version,
        material_refs,
      },
    });
    const goals = t.memberships.filter((m) => m.review_wave === recipe.wave);
    equalKeys(
      Object.keys(reviews),
      goals.map((m) => m.set_code),
      "复核去向不符 " + slot,
    );
    for (const { set_code, method, method_version, stratum, answer_type, pair_id } of goals) {
      const { kind, ref, source_refs = [], tool_budget } = reviews[set_code];
      const key = slot + "/" + method;
      const draft = suggestions.get(key);
      assert(draft, "缺候选建议 " + key);
      equalKeys(
        Object.keys(draft),
        ["slot", "method", "input_sha256", "expected"],
        "建议字段错误 " + key,
      );
      assert.equal(draft.input_sha256, hash(visible_input), "题面已变，须重做判据 " + slot);
      suggestions.delete(key);
      const { expected } = draft;
      if (expected.allowed_sources)
        equalKeys(expected.allowed_sources, source_refs, "来源需事先登记 " + key);
      for (const fact of expected.facts ?? []) {
        assert.equal(fact.verification_ref, ref);
        assert(!text.replaceAll(",", "").includes(fact.value), "题面泄露数值 " + slot);
      }
      members.push({
        set_key: set_code,
        external_id: topic_id,
        source_revision,
        stratum,
        partition: batch.partition,
        exposure: "exposed",
        ...(answer_type ? { answer_type } : {}),
        ...(pair_id ? { pair_id } : {}),
        environment: { ...environment, ...(tool_budget ? { tool_budget } : {}) },
        script,
        proposal: {
          payload: { method, method_version, expected_schema_version: 1, expected },
          evidence_refs: [...source_refs, ref],
          checks: [{ kind, status: "pending", ref }],
          proposer_ref: [batch.batch_id, topic_id, set_code, "v" + recipe.package_revision].join(
            "-",
          ),
        },
      });
    }
  }
  assert.equal(suggestions.size, 0, "有未计划的候选建议");
  const sets = plans
    .filter((p) => members.some((m) => m.set_key === p.code))
    .map(({ code, ...fields }) => ({ set_key: code, ...fields }));
  const { namespace, package_id, package_revision } = recipe;
  return { schema_version: 1, namespace, package_id, package_revision, sets, cases, members };
}

// 调用同一课现有的 JSON Schema 和跨行引用检查器。通过后再原子放入工作目录。
export function build(id, checkOnly) {
  const data = inputs(id);
  const pkg = assemble(data);
  assert(Number.isSafeInteger(pkg.package_revision) && pkg.package_revision >= 1);
  const revision = pkg.package_revision === 1 ? id : id + "-v" + pkg.package_revision;
  const out = path("../../../../work/lesson37/production/" + revision);
  if (!checkOnly) mkdirSync(out, { recursive: true, mode: 0o700 });
  const file = join(out, "package.json");
  const stage = checkOnly ? null : mkdtempSync(join(out, ".pack-"));
  try {
    const target = stage ? join(stage, "package.json") : file;
    if (stage) writeFileSync(target, pretty(pkg), { flag: "wx", mode: 0o600 });
    const summary = JSON.parse(
      execFileSync(process.execPath, [path("../document/check-package.mjs"), "--file", target], {
        encoding: "utf8",
      }),
    );
    const { recipe, questions, proposals } = data;
    const manifest = {
      batch_id: id,
      package_id: pkg.package_id,
      package_revision: pkg.package_revision,
      inputs_sha256: Object.fromEntries(
        Object.entries(data).map(([key, item]) => [key, hash(item)]),
      ),
      questions: { model: questions.model, prompt_version: questions.prompt_version },
      proposals: {
        model: proposals.model,
        prompt_version: proposals.prompt_version,
        proposer_refs: pkg.members.map((m) => m.proposal.proposer_ref),
      },
      package: summary,
    };
    const files = {
      "questions.json": pretty(
        pkg.cases.map(({ external_id, visible_input }) => ({ external_id, visible_input })),
      ),
      "question-cards.jsonl": taskCards(data),
      "manifest.json": pretty(manifest),
      "package.json": pretty(pkg),
    };
    const missing = [];
    for (const [name, content] of Object.entries(files)) {
      const dest = join(out, name);
      if (checkOnly || existsSync(dest))
        assert(
          readFileSync(dest, "utf8") === content,
          name + " 内容变更，须保留旧版并使用独立修订",
        );
      else {
        if (name !== "package.json")
          writeFileSync(join(stage, name), content, { flag: "wx", mode: 0o600 });
        missing.push(name);
      }
    }
    for (const name of missing) linkSync(join(stage, name), join(out, name));
    return manifest;
  } finally {
    if (stage) rmSync(stage, { recursive: true, force: true });
  }
}

if (import.meta.main) {
  const [id = "A01", flag, ...extra] = process.argv.slice(2);
  assert(
    !extra.length && [undefined, "--check", "--cards"].includes(flag),
    "用法 node pack.mjs A01 [--cards | --check]",
  );
  if (flag === "--cards") process.stdout.write(taskCards(configuration(id)));
  else {
    const result = build(id, flag === "--check");
    console.log(JSON.stringify({ batch_id: id, ...result.package }, null, 2));
  }
}
