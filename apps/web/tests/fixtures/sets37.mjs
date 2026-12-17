// Browser-only samples. Build from the two public drafts, never from a held-out dataset.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { writeFileSync, rmSync } from "node:fs";
import { isAbsolute } from "node:path";
import { fileURLToPath } from "node:url";
import { fixtureId } from "../../scripts/db-seed.mjs";
import {
  assemble,
  inputs,
} from "../../../../mai-specs/958-lesson-37-eval-dataset-construction/design/production/pack.mjs";
import { validation } from "../../../../mai-specs/958-lesson-37-eval-dataset-construction/design/production/validation.mjs";

const database = new URL(process.env.WEB_TEST_DATABASE_URL);
const registry = process.env.COMPASS_EVALOPS_MATERIALS;
assert(
  process.env.WEB_TEST_SETS37_FIXTURE === "true" &&
    process.env.WEB_TEST_EXTERNAL_SERVER !== "true" &&
    ["postgres:", "postgresql:"].includes(database.protocol) &&
    ["127.0.0.1", "[::1]", "localhost"].includes(database.hostname) &&
    !database.search &&
    /^\/compass_web_test_[a-z0-9_]+$/.test(database.pathname),
  "仅允许本地专用 Web 测试库。",
);
assert(registry && isAbsolute(registry), "请为临时材料清单设置独立的绝对路径。");

const pilot = assemble(inputs("A01"));
const second = validation().pkg;
const sources = new Map([...pilot.cases, ...second.cases].map((c) => [c.external_id, c]));
const members = [...pilot.members, ...second.members].filter((m) => m.set_key === "E01");
assert.equal(members.length, 90);
assert(members.every((m) => m.partition === "validation"));
const cases = members.map((m) => sources.get(m.external_id));
const sample = members.find((m) => m.external_id === "C002");
const mockRef = "browser-only-test-material";

// Exercise sparse turn counts and hidden test rows without publishing any test prompts.
function addMock(id, turns, hidden) {
  const item = structuredClone(sources.get(sample.external_id));
  const member = structuredClone(sample);
  item.external_id = member.external_id = id;
  item.family_id = "family-" + id;
  item.origin = "浏览器合成样本";
  item.visible_input = {
    question: (hidden ? "隔离测试专用占位题 " : "长对话展示样例 ") + id,
    history: Array.from({ length: turns }, (_, i) => [
      { turn_id: "u" + i, role: "user", text: "查看第 " + (i + 1) + " 周" },
      { turn_id: "a" + i, role: "assistant", text: "已切换查询周。" },
    ]).flat(),
  };
  if (hidden) {
    item.provenance.material_refs = [mockRef];
    member.partition = "test";
    member.exposure = "clear";
  }
  cases.push(item);
  members.push(member);
}
for (const n of [5, 10, 20]) addMock("L" + n, n, false);
for (let i = 0; i < 60; i++) addMock("H" + i, i % 3, true);

const pkg = {
  ...pilot,
  namespace: "browser-sets37",
  package_id: "browser-demo",
  sets: pilot.sets.filter((s) => s.set_key === "E01"),
  cases,
  members,
};
const refs = new Set([
  ...cases.flatMap((c) => c.provenance.material_refs),
  ...members.flatMap((m) => [...m.environment.fixture_refs, ...m.proposal.evidence_refs]),
]);
const tenantId = fixtureId(10),
  workspaceId = fixtureId(20),
  actor = fixtureId(1);
const materials = {
  tenantId,
  workspaceId,
  readers: [actor],
  expiresAt: new Date(Date.now() + 3600000).toISOString(),
  roster: [{ actor, methods: ["route_intent"], revision: "browser-test" }],
  materials: [...refs].map((ref) => ({
    ref,
    text: "浏览器模拟材料 " + ref,
    testOnly: ref === mockRef,
  })),
};
const file = registry + ".package.json";
const cli = fileURLToPath(new URL("../../scripts/evalops-import.mjs", import.meta.url));
function run(...flags) {
  return JSON.parse(
    execFileSync(
      process.execPath,
      [cli, "--file", file, "--tenant", tenantId, "--workspace", workspaceId, ...flags],
      {
        encoding: "utf8",
        env: { ...process.env, WEB_DATABASE_URL: database.href, WEB_AUTH_ALLOW_LOCAL_HTTP: "true" },
      },
    ),
  );
}
const options = { flag: "wx", mode: 0o600 };
writeFileSync(file, JSON.stringify(pkg), options);
try {
  writeFileSync(registry, JSON.stringify(materials), options);
  const plan = run("--dry-run");
  const receipt = run(
    "--apply",
    "--expect-digest",
    plan.content_digest,
    "--expect-plan",
    plan.plan_digest,
  );
  assert.equal(receipt.mapping.members.length, 153);
} finally {
  rmSync(file);
}
