import { parseArgs } from "node:util";
import { registerHooks } from "node:module";
import { existsSync } from "node:fs";
import { readFile } from "node:fs/promises";

// Node 24 runs the same server-only TypeScript services as the Web process.
// Resolve their extensionless imports and JSON inside this Web tree only.
const root = new URL("../src/", import.meta.url).href;
registerHooks({
  resolve(specifier, context, next) {
    if (context.parentURL?.startsWith(root)) {
      if (specifier === "server-only")
        return next(specifier, { ...context, conditions: [...context.conditions, "react-server"] });
      if (specifier.startsWith(".")) {
        if (specifier.endsWith(".json"))
          return next(specifier, { ...context, importAttributes: { type: "json" } });
        for (const suffix of [".ts", "/index.ts"]) {
          const file = new URL(specifier + suffix, context.parentURL);
          if (file.href.startsWith(root) && existsSync(file)) return next(file.href, context);
        }
      }
    }
    return next(specifier, context);
  },
  load(url, context, next) {
    if (url.startsWith(new URL("../", import.meta.url).href) && url.endsWith(".json"))
      return next(url, { ...context, importAttributes: { type: "json" } });
    return next(url, context);
  },
});

const { importPackage } = await import("../src/server/modules/evalops/sets/import.ts");
const { ApplicationError } = await import("../src/server/platform/errors.ts");
const { closeDatabase } = await import("../src/server/platform/db/index.ts");
function usage() {
  console.error(
    "用法：node apps/web/scripts/evalops-import.mjs --file <包> --tenant <UUID> --workspace <UUID> (--dry-run | --apply --expect-digest <摘要> --expect-plan <摘要>)",
  );
  process.exitCode = 2;
}
async function main() {
  const text = { type: "string" },
    flag = { type: "boolean" };
  let args;
  try {
    args = parseArgs({
      options: {
        file: text,
        tenant: text,
        workspace: text,
        "dry-run": flag,
        apply: flag,
        "expect-digest": text,
        "expect-plan": text,
      },
    }).values;
  } catch {
    return usage();
  }
  if (
    !args.file ||
    !args.tenant ||
    !args.workspace ||
    Boolean(args.apply) === Boolean(args["dry-run"])
  )
    return usage();
  const content_digest = args["expect-digest"],
    plan_digest = args["expect-plan"];
  if (
    args.apply
      ? ![content_digest, plan_digest].every((v) => /^[a-f0-9]{64}$/.test(v))
      : content_digest || plan_digest
  )
    return usage();
  const result = await importPackage({
    token: process.env.COMPASS_EVALOPS_SESSION ?? "",
    tenantId: args.tenant,
    workspaceId: args.workspace,
    apply: args.apply ? { content_digest, plan_digest } : undefined,
    read: async () => {
      try {
        return new TextDecoder("utf-8", { fatal: true }).decode(await readFile(args.file));
      } catch {
        throw new ApplicationError("validation_failed", "题包文件不可读或编码错误。");
      }
    },
  });
  console.log(JSON.stringify({ mode: args.apply ? "apply" : "dry-run", ...result }));
}

try {
  await main();
} catch (error) {
  // Never print raw driver errors, SQL, credentials, prompts or the input file.
  if (error instanceof ApplicationError) console.error(error.code, error.message);
  else if (error?.name === "ZodError") usage();
  else
    console.error(
      "导入失败，请检查数据库连接、迁移版本与输入约束。",
      /^[A-Z0-9]{5}$/.test(error?.code) ? error.code : "",
    );
  process.exitCode = 1;
} finally {
  await closeDatabase();
}
