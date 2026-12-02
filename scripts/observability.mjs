import { spawnSync } from "node:child_process";
import { randomBytes, randomUUID } from "node:crypto";
import { chmodSync, existsSync, mkdirSync, writeFileSync } from "node:fs";
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
export const composeFile = path.join(root, "deploy", "compose", "observability.yaml");
export const projectName = "compass-observability";
export const observabilityDir = path.join(root, "work", "observability");
export const stackEnv = path.join(observabilityDir, "stack.env");
export const agentEnv = path.join(observabilityDir, "agent.env");
export const webEnv = path.join(observabilityDir, "web.env");
const uiPort = 8104;
const uiUrl = `http://127.0.0.1:${uiPort}`;

function usage() {
  return [
    "pnpm observability <init|up|status|logs|down> [service]",
    "",
    "  init    generate private stack.env / agent.env / web.env (refuses overwrite)",
    "  up      start the six Langfuse services and wait for health",
    "  status  show container state, health and ports for this stack",
    "  logs    print the last 200 log lines (optionally for one service)",
    "  down    stop the stack; all volumes are preserved",
    "",
    "The stack is independent from the Compass app. Secrets are never printed.",
  ].join("\n");
}

function base64url(bytes) {
  return randomBytes(bytes).toString("base64url");
}

export function randomObservabilitySecrets() {
  const publicKey = `pk-lf-${randomBytes(12).toString("hex")}`;
  const secretKey = `sk-lf-${randomBytes(20).toString("hex")}`;
  return {
    postgresPassword: base64url(18),
    clickhousePassword: base64url(18),
    redisPassword: base64url(18),
    minioUser: "compass-minio",
    minioPassword: base64url(18),
    salt: base64url(24),
    encryptionKey: randomBytes(32).toString("hex"),
    nextAuthSecret: base64url(32),
    projectId: randomUUID(),
    publicKey,
    secretKey,
    adminEmail: "admin@compass.local",
    adminPassword: base64url(18),
  };
}

export function observationEnvFiles(secrets) {
  const stack = [
    `LANGFUSE_POSTGRES_PASSWORD=${secrets.postgresPassword}`,
    `LANGFUSE_CLICKHOUSE_PASSWORD=${secrets.clickhousePassword}`,
    `LANGFUSE_REDIS_PASSWORD=${secrets.redisPassword}`,
    `LANGFUSE_MINIO_USER=${secrets.minioUser}`,
    `LANGFUSE_MINIO_PASSWORD=${secrets.minioPassword}`,
    `LANGFUSE_SALT=${secrets.salt}`,
    `LANGFUSE_ENCRYPTION_KEY=${secrets.encryptionKey}`,
    `LANGFUSE_NEXTAUTH_SECRET=${secrets.nextAuthSecret}`,
    `LANGFUSE_PROJECT_ID=${secrets.projectId}`,
    `LANGFUSE_PUBLIC_KEY=${secrets.publicKey}`,
    `LANGFUSE_SECRET_KEY=${secrets.secretKey}`,
    `LANGFUSE_ADMIN_EMAIL=${secrets.adminEmail}`,
    `LANGFUSE_ADMIN_PASSWORD=${secrets.adminPassword}`,
  ].join("\n");
  const agent = [
    "COMPASS_OBSERVABILITY_ENABLED=true",
    "COMPASS_OBSERVABILITY_SAMPLE_RATIO=1",
    "COMPASS_LANGFUSE_BASE_URL=http://langfuse-web:3000",
    `COMPASS_LANGFUSE_PUBLIC_KEY=${secrets.publicKey}`,
    `COMPASS_LANGFUSE_SECRET_KEY=${secrets.secretKey}`,
    "COMPASS_OBSERVABILITY_ENVIRONMENT=local",
    "COMPASS_OBSERVABILITY_CAPTURE_CONTENT=true",
  ].join("\n");
  const web = [`COMPASS_LANGFUSE_PROJECT_URL=${uiUrl}/project/${secrets.projectId}`].join("\n");
  return {
    stack: `${stack}\n`,
    agent: `${agent}\n`,
    web: `${web}\n`,
  };
}

function writePrivate(file, content) {
  writeFileSync(file, content, { mode: 0o600 });
  try {
    chmodSync(file, 0o600);
  } catch {
    // Windows cannot express POSIX modes; the files stay inside the ignored work/.
  }
}

export function initObservability(secrets = randomObservabilitySecrets()) {
  const targets = [stackEnv, agentEnv, webEnv];
  const existing = targets.filter((file) => existsSync(file));
  if (existing.length)
    throw new Error(
      `Refusing to overwrite private configuration: ${existing.map((file) => path.relative(root, file)).join(", ")}`,
    );
  mkdirSync(observabilityDir, { recursive: true });
  const files = observationEnvFiles(secrets);
  writePrivate(stackEnv, files.stack);
  writePrivate(agentEnv, files.agent);
  writePrivate(webEnv, files.web);
  return { stackEnv, agentEnv, webEnv };
}

function execute(args, { capture = false } = {}) {
  const result = spawnSync("docker", args, {
    cwd: root,
    encoding: "utf8",
    stdio: capture ? ["ignore", "pipe", "pipe"] : "inherit",
    timeout: 20 * 60_000,
  });
  if (result.error || result.status !== 0) {
    const detail = capture && result.stderr ? `: ${result.stderr.trim()}` : "";
    throw new Error(`docker ${args.join(" ")} failed${detail}`);
  }
  return result.stdout ?? "";
}

function composeArgs(...args) {
  return [
    "compose",
    "--project-name",
    projectName,
    "--env-file",
    stackEnv,
    "-f",
    composeFile,
    ...args,
  ];
}

function compose(...args) {
  return execute(composeArgs(...args));
}

function composeCapture(...args) {
  return execute(composeArgs(...args), { capture: true });
}

function requireStack() {
  if (!existsSync(stackEnv))
    throw new Error("Missing work/observability/stack.env; run: pnpm observability init");
}

function portFree(port) {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", () =>
      reject(new Error(`Port ${port} is occupied. Stop that service before starting Langfuse.`)),
    );
    server.listen(port, "127.0.0.1", () => server.close(() => resolve(true)));
  });
}

function parseContainerRows(output) {
  const text = output.trim();
  if (!text) return [];
  const rows = text.startsWith("[")
    ? JSON.parse(text)
    : text
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean)
        .map((line) => JSON.parse(line));
  return rows.map((row) => ({
    name: row.Name ?? row.name ?? "",
    service: row.Service ?? row.service ?? "",
    state: row.State ?? row.state ?? "",
    health: row.Health ?? row.health ?? "",
    ports: row.Publishers ?? row.ports ?? "",
  }));
}

function printStatus() {
  const rows = parseContainerRows(composeCapture("ps", "--all", "--format", "json"));
  if (!rows.length) {
    console.log("Observability stack has no containers. Run: pnpm observability up");
    return;
  }
  for (const row of rows) {
    const ports = Array.isArray(row.ports)
      ? row.ports
          .map((publisher) => publisher?.URL ?? "")
          .filter(Boolean)
          .join(" ")
      : String(row.ports ?? "");
    console.log(
      `${row.service.padEnd(24)} ${row.state.padEnd(10)} ${row.health.padEnd(10)} ${ports}`,
    );
  }
  console.log(`UI: ${uiUrl} (loopback only)`);
}

async function up() {
  requireStack();
  const running = composeCapture("ps", "-q", "langfuse-web").trim();
  if (!running) await portFree(uiPort);
  compose("--profile", "observability", "up", "-d", "--wait");
  console.log(`Langfuse is healthy: ${uiUrl}`);
  printStatus();
  console.log(
    "MinIO creates the langfuse bucket at startup; if uploads fail, inspect langfuse-minio logs.",
  );
}

async function main(args) {
  const action = args[0] ?? "status";
  const service = args[1];
  if (action === "--help" || action === "-h" || action === "help") {
    console.log(usage());
    return;
  }
  if (action === "init") {
    const files = initObservability();
    console.log("Created private observation configuration:");
    for (const file of [files.stackEnv, files.agentEnv, files.webEnv])
      console.log(`  ${path.relative(root, file)}`);
    console.log("These files contain secrets, are ignored by Git and must not be shared.");
    console.log("Next:");
    console.log("  1. pnpm observability up");
    console.log(`  2. Open ${uiUrl} and sign in with the administrator in stack.env.`);
    console.log("  3. pnpm deploy agent   # optional agent.env is loaded by Compose");
    console.log("  4. pnpm deploy web     # optional web.env enables the Langfuse entry");
    return;
  }
  if (action === "up") {
    await up();
    return;
  }
  if (action === "status") {
    requireStack();
    printStatus();
    return;
  }
  if (action === "logs") {
    requireStack();
    compose("logs", "--tail=200", "--no-color", ...(service ? [service] : []));
    return;
  }
  if (action === "down") {
    requireStack();
    compose("--profile", "observability", "down");
    console.log("Observability services stopped. Volumes and all observation data are preserved.");
    return;
  }
  throw new Error(`Unknown action "${action}".\n\n${usage()}`);
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    await main(process.argv.slice(2));
  } catch (error) {
    console.error(error instanceof Error ? error.message : String(error));
    process.exitCode = 1;
  }
}
