// 从 Compass 根目录用 Node 24 执行。默认只检查，--write 同步本课离线产物。
import { readFile, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { format, resolveConfig } from "prettier";
import {
  registry,
  dictionaryVersion,
  coverageStates,
  levels,
  feasibility,
} from "../../../apps/web/src/contracts/evalops-registry.ts";
import { valueSets } from "../../../apps/web/src/contracts/evalops-values.ts";
import schema from "../../../apps/web/src/contracts/case-v2.schema.ts";

const mode = process.argv[2] ?? "--check";
if (!["--check", "--write"].includes(mode)) throw new Error("使用 --check 或 --write");
const local = (file) => new URL(file, import.meta.url);
async function sync(name, data) {
  const filepath = fileURLToPath(local(name));
  const output = await format(data, { ...(await resolveConfig(filepath)), filepath });
  if (mode === "--write") await writeFile(filepath, output);
  else if ((await readFile(filepath, "utf8")) !== output)
    throw new Error(`${name} 与注册表不一致，请用 --write 同步`);
  console.log(mode, name);
}

const snapshot = {
  dictionaryVersion,
  coverageStates,
  levels,
  feasibility,
  valueSets: { ...valueSets, kind: valueSets.kind.filter(({ value }) => value === "run") },
  registry: registry.map(({ options: _options, ...field }) => field),
};
const template = await readFile(local("prototype/feature-fields.template.js"), "utf8");
await sync(
  "prototype/feature-fields.js",
  `// 由 spec/sync-registry.mjs 生成。字段和枚举在 Web 注册表维护，交互见 feature-fields.template.js。
const EvalRegistry = ${JSON.stringify(snapshot, null, 2)};
for (const field of EvalRegistry.registry) field.options = EvalRegistry.valueSets[field.values] ?? [];
${template}`,
);
await sync("schema/case-v2.schema.json", JSON.stringify(schema, null, 2));
