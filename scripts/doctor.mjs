import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { resolveCommand } from "./command.mjs";
const checks = [
  ["node", ["--version"]],
  ["pnpm", ["--version"]],
  ["uv", ["--version"]],
  ["docker", ["compose", "version"]],
  ["docker", ["info", "--format", "{{.ServerVersion}}"]],
];
let failed = false;
for (const [cmd, args] of checks) {
  const resolved = resolveCommand(cmd, args);
  const result = spawnSync(resolved.command, resolved.args, {
    encoding: "utf8",
    timeout: 15000,
    windowsHide: true,
    ...resolved.options,
  });
  const ok = !result.error && result.status === 0;
  console.log(
    `${ok ? "OK" : "FAIL"} ${cmd} ${args.join(" ")}: ${ok ? result.stdout.trim() : "unavailable"}`,
  );
  failed ||= !ok;
}
console.log(
  existsSync(".env") ? "OK .env" : "NOTE copy .env.example to .env before local development",
);
process.exitCode = failed ? 1 : 0;
