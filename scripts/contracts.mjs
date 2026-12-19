import { spawnSync } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { resolveCommand } from "./command.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const temp = mkdtempSync(path.join(tmpdir(), "compass-contracts-"));
// Windows 中文区域默认 GBK，强制开启 Python UTF-8 模式（不改动参与 POLICY_DIGEST 哈希的源码文件）。
const env = { PYTHONUTF8: "1", ...process.env };
function run(cmd, args) {
  const resolved = resolveCommand(cmd, args, env);
  const result = spawnSync(resolved.command, resolved.args, {
    cwd: root,
    env,
    stdio: "inherit",
    windowsHide: true,
    ...resolved.options,
  });
  if (result.error || result.status !== 0) throw new Error(`Contract command failed: ${cmd}`);
}
try {
  run("uv", [
    "run",
    "--locked",
    "--package",
    "compass-agent",
    "python",
    "scripts/export-contracts.py",
    temp,
  ]);
  run("pnpm", [
    "exec",
    "openapi-typescript",
    path.join(temp, "openapi.json"),
    "-o",
    path.join(temp, "api.ts"),
  ]);
  const outputs = [
    ["openapi.json", "contracts/openapi.json"],
    ["demo-overview.schema.json", "contracts/demo-overview.schema.json"],
    ["api.ts", "apps/web/src/generated/api.ts"],
    ["demo-overview.schema.json", "apps/web/src/generated/demo-overview.schema.json"],
    ["model-contracts.schema.json", "contracts/model-contracts.schema.json"],
    ["model-contracts.schema.json", "apps/web/src/generated/model-contracts.schema.json"],
    ["run-stream.schema.json", "contracts/run-stream.schema.json"],
    ["run-stream.schema.json", "apps/web/src/generated/run-stream.schema.json"],
    ["run-stream-limits.ts", "contracts/run-stream-limits.ts"],
    ["run-stream-limits.ts", "apps/web/src/generated/run-stream-limits.ts"],
  ];
  for (const [source, dest] of outputs) {
    const target = path.join(root, dest);
    if (process.argv.includes("--check")) {
      if (
        !existsSync(target) ||
        !readFileSync(target).equals(readFileSync(path.join(temp, source)))
      )
        throw new Error(`Contract drift: ${dest}; run pnpm contracts`);
    } else {
      mkdirSync(path.dirname(target), { recursive: true });
      copyFileSync(path.join(temp, source), target);
    }
  }
  console.log(
    process.argv.includes("--check")
      ? "Contracts match their Python source."
      : "Contracts generated.",
  );
} finally {
  rmSync(temp, { recursive: true, force: true });
}
