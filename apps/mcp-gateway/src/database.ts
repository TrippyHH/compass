import pg from "pg";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { resolve } from "node:path";
const root = resolve("db/main");
const action = process.argv[2];
const env = process.env;
const hash = (x: string) => createHash("sha256").update(x).digest("hex");
const steps = ["0001_registry", "0002_governance"].map((name) =>
  readFileSync(root + "/migrations/" + name + ".sql", "utf8").replaceAll("\r\n", "\n"),
);
const start = Number(process.argv[process.argv.indexOf("--from") + 1]?.replace(/^empty$/, "0"));
function version(n: number) {
  return String(n).padStart(4, "0");
}
const sql = (i: number) =>
  steps[i] +
  "\nINSERT INTO gateway_meta.gateway_revision VALUES (" +
  (i + 1) +
  ",'" +
  hash(steps[i]) +
  "');\n";
const initial =
  "CREATE SCHEMA gateway_meta;\nCREATE TABLE gateway_meta.gateway_revision (version int PRIMARY KEY, digest text NOT NULL);\n";
const artifacts: Record<string, string> = {
  "bootstrap.sql": initial + sql(0) + sql(1),
  "upgrades/0001__0002.sql": sql(1),
};
artifacts["manifest.json"] =
  JSON.stringify(
    {
      version: "0002",
      files: Object.fromEntries(Object.entries(artifacts).map(([k, v]) => [k, hash(v)])),
    },
    null,
    2,
  ) + "\n";
function verify() {
  for (const [file, content] of Object.entries(artifacts)) {
    const path = root + "/sql/" + file;
    if (action === "sql") writeFileSync(path, content);
    else if (readFileSync(path, "utf8").replaceAll("\r\n", "\n") !== content)
      throw Error("SQL drift: " + file);
  }
}
function ident(value: string) {
  if (!/^[a-z][a-z0-9_]{1,62}$/.test(value)) throw Error("invalid identifier");
  return '"' + value + '"';
}
async function database() {
  if (action.startsWith("sql")) {
    if (action === "sql") mkdirSync(root + "/sql/upgrades", { recursive: true });
    verify();
    return;
  }
  // 未启用网关的旧工作区仍可从根目录迁移 Web 和 Agent。部分配置必须报错。
  if (
    ["provision", "migrate"].includes(action) &&
    !env.MCP_GATEWAY_DATABASE_URL &&
    !env.MCP_GATEWAY_MIGRATION_DATABASE_URL &&
    !env.MCP_GATEWAY_PROVISION_DATABASE_URL
  ) {
    console.log("mcp-gateway/main disabled");
    return;
  }
  if (!["provision", "migrate", "apply-sql"].includes(action)) throw Error("invalid action");
  const migration = new URL(env.MCP_GATEWAY_MIGRATION_DATABASE_URL!);
  const runtime = new URL(env.MCP_GATEWAY_DATABASE_URL!);
  const db = migration.pathname.slice(1),
    writer = ident(migration.username),
    reader = ident(runtime.username);
  if (
    !db.includes("gateway") ||
    migration.host !== runtime.host ||
    migration.pathname !== runtime.pathname ||
    reader === writer
  )
    throw Error("gateway database mismatch");
  const provision = action === "provision";
  const client = new pg.Client({
    connectionString: provision ? env.MCP_GATEWAY_PROVISION_DATABASE_URL : migration.href,
  });
  if (
    provision &&
    (!env.MCP_GATEWAY_PROVISION_DATABASE_URL ||
      new URL(env.MCP_GATEWAY_PROVISION_DATABASE_URL).host !== migration.host)
  )
    throw Error("invalid provision URL");
  await client.connect();
  try {
    if (provision) {
      for (const url of [migration, runtime]) {
        if (!url.password) throw Error("missing credential");
        if (
          !(await client.query("select 1 from pg_roles where rolname=$1", [url.username])).rowCount
        )
          await client.query(
            "create role " +
              ident(url.username) +
              " login password " +
              pg.escapeLiteral(decodeURIComponent(url.password)),
          );
      }
      if (!(await client.query("select 1 from pg_database where datname=$1", [db])).rowCount) {
        await client.query("create database " + ident(db) + " owner " + writer);
        await client.query("COMMENT ON DATABASE " + ident(db) + " IS 'compass:mcp-gateway/main'");
      }
      return;
    }
    verify();
    await client.query("begin");
    await client.query("select pg_advisory_xact_lock(965001)");
    // 连接名可能配置错误，只允许管理由供应步骤明确登记的专库。
    const identity = await client.query(
      "SELECT 1 FROM pg_database WHERE datname=current_database() AND datname=$1 AND pg_get_userbyid(datdba)=current_user AND shobj_description(oid,'pg_database')='compass:mcp-gateway/main'",
      [db],
    );
    if (!identity.rowCount) throw Error("unrecognized gateway database");
    const exists = (
      await client.query("select to_regclass('gateway_meta.gateway_revision') present")
    ).rows[0].present;
    const history = exists
      ? (await client.query("select * from gateway_meta.gateway_revision order by version")).rows
      : [];
    if (exists && !history.length) throw Error("empty migration history");
    if (history.some((r, i) => r.version !== i + 1 || !steps[i] || hash(steps[i]) !== r.digest))
      throw Error("migration history conflict");
    const target = process.argv.includes("--to")
      ? Number(process.argv[process.argv.indexOf("--to") + 1])
      : steps.length;
    if (![1, 2].includes(target) || target < history.length)
      throw Error("invalid migration target");
    if (action === "apply-sql") {
      if (history.length !== start || target !== 2) throw Error("unexpected starting revision");
      if (start < 2)
        await client.query(artifacts[start ? "upgrades/0001__0002.sql" : "bootstrap.sql"]);
    } else {
      if (!exists) await client.query(initial);
      for (let i = history.length; i < target; i++) await client.query(sql(i));
    }
    // 仅给运行角色发放必要能力，审计和版本历史只允许追加。
    await client.query(
      "REVOKE CREATE ON SCHEMA public FROM PUBLIC; GRANT USAGE ON SCHEMA gateway TO " +
        reader +
        "; GRANT SELECT,INSERT ON ALL TABLES IN SCHEMA gateway TO " +
        reader +
        "; GRANT USAGE ON ALL SEQUENCES IN SCHEMA gateway TO " +
        reader +
        "; GRANT UPDATE ON gateway.servers,gateway.tools,gateway.tokens TO " +
        reader +
        "; GRANT DELETE ON gateway.sessions TO " +
        reader +
        (target === 2
          ? "; GRANT UPDATE ON gateway.approvals,gateway.alerts,gateway.boards TO " + reader
          : ""),
    );
    await client.query("commit");
    console.log(
      "mcp-gateway/main",
      version(target),
      history.length === target ? "already_applied" : "applied",
    );
  } finally {
    await client.end();
  }
}
await database();
