// 仅生成供材料维护人检查的副本，沿用工作区原有的阅读授权与专项名单。
import { readFileSync, writeFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { join } from "node:path";
import assert from "node:assert/strict";

const [wave, base, out] = process.argv.slice(2);
assert(
  ["A01", "B"].includes(wave) && base && out,
  "用法 node register-materials.mjs A01|B <原清单> <新文件>",
);
const dir = "work/lesson37";
const load = (path) => JSON.parse(readFileSync(path, "utf8"));
const data = load(base);
assert(
  data.tenantId &&
    data.workspaceId &&
    data.readers?.length &&
    Date.parse(data.expiresAt) > Date.now(),
  "检查目标工作区与阅读授权",
);
const entries = new Map(data.materials.map((x) => [x.ref, x]));
assert.equal(entries.size, data.materials.length);
const input = load(
  join(dir, wave === "A01" ? "verification/materials.json" : "production/B/materials.json"),
);
const reports = new Map(
  wave === "B" ? load(join(dir, "b-ledger.json")).map((x) => [x.ref, x.text]) : [],
);
if (wave === "B") assert.equal(reports.size, 10);
for (const { ref, text } of input) {
  const full = reports.has(ref) ? text + "\n" + reports.get(ref) : text;
  reports.delete(ref);
  const item = { ref, text: full, digest: createHash("sha256").update(full).digest("hex") };
  const prev = entries.get(ref);
  if (prev)
    assert(
      !prev.revoked && prev.text === full && (!prev.digest || item.digest === prev.digest),
      "材料已变化，需独立修订 " + ref,
    );
  else entries.set(ref, item);
}
assert(!reports.size);
const pkg = load(join(dir, "production", wave, "package.json"));
const refs = new Set(
  [
    ...pkg.cases.flatMap((c) => c.provenance.material_refs),
    ...pkg.members.flatMap((m) => [
      ...m.environment.fixture_refs,
      m.environment.scope_ref,
      ...m.proposal.evidence_refs,
    ]),
  ].filter(Boolean),
);
for (const ref of refs)
  assert(entries.has(ref) && !entries.get(ref).revoked, "缺少可读材料 " + ref);
data.materials = [...entries.values()];
writeFileSync(out, JSON.stringify(data, null, 2) + "\n", { flag: "wx", mode: 0o600 });
console.log({ wave, references: refs.size, materials: entries.size });
