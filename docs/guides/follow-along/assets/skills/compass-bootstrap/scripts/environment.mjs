// Prepare only the local v0.0.1 environment. Never log parsed values.
import { createHash, randomBytes } from "node:crypto";
import {
  chmodSync,
  lstatSync,
  mkdtempSync,
  readFileSync,
  realpathSync,
  renameSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { basename, join, resolve } from "node:path";
import { parseEnv } from "node:util";

const exampleHash =
  "f52b71b5947bc61aba239a0ce21c6a8ed75fc8f9fe882b7fe08d5b5e63c8c7a5";
const fixture = "WEB_FIXTURE_PASSWORD";

function verify(ok, reason) {
  if (!ok) {
    const error = new Error();
    error.safeReason = reason;
    throw error;
  }
}

function validate(values, template) {
  for (const [key, expected] of Object.entries(template)) {
    const value = values[key];
    verify(value, "未设置 " + key);
    if (key.endsWith("DATABASE_URL")) {
      const url = new URL(value);
      verify(url.password, "连接缺少本地密码 " + key);
      const ref = new URL(expected);
      url.password = ref.password = "";
      verify(
        url.href === ref.href,
        "数据库地址、库名或角色偏离本机脚手架 " + key,
      );
    } else if (key === "WEB_SESSION_TTL_SECONDS") {
      verify(/^[1-9][0-9]*$/.test(value), "会话有效期无效");
    } else {
      verify(value === expected, "配置与基础服务不匹配 " + key);
    }
  }
  for (const key of [...Object.keys(template), fixture]) {
    verify(
      process.env[key] === undefined || process.env[key] === values[key],
      "当前终端存在覆盖项，请仅在本次子进程中隔离 " + key,
    );
  }
  for (const key of [
    "COMPOSE_PROJECT_NAME",
    "COMPOSE_FILE",
    "COMPASS_WEB_URL",
    "COMPASS_HOME_URL",
    "PGHOST",
    "PGHOSTADDR",
    "PGSERVICE",
    "PGPORT",
    "PGOPTIONS",
    "PGDATABASE",
  ]) {
    verify(
      !process.env[key] && !values[key],
      "检测到可能覆盖本地目标的设置 " + key,
    );
  }
  for (const key of ["DOCKER_CONTEXT", "DOCKER_HOST"]) {
    verify(!values[key], "请从基础 .env 中隔离 Docker 选择项 " + key);
  }
  const password = values[fixture];
  verify(
    password &&
      [...password].length >= 12 &&
      [...password].length <= 128 &&
      Buffer.byteLength(password) <= 512,
    "请核对教学账号密码长度，已有值未修改",
  );
}

function run() {
  const [mode, option, arg] = process.argv.slice(2);
  verify(
    ["check", "configure"].includes(mode) && option === "--base" && arg,
    "用法 environment.mjs check|configure --base 目录",
  );
  const base = realpathSync(arg);
  verify(
    basename(base) === ".compass-base" && base === resolve(arg),
    "需使用基础快照真实路径",
  );
  const sample = join(base, ".env.example");
  const path = join(base, ".env");
  verify(lstatSync(sample).isFile(), "需要普通文件 .env.example");
  const text = readFileSync(sample, "utf8");
  verify(
    createHash("sha256").update(text).digest("hex") === exampleHash,
    "模板和 v0.0.1 不匹配，请核对快照",
  );
  const stat = lstatSync(path, { throwIfNoEntry: false });
  verify(
    !stat || (stat.isFile() && stat.nlink === 1),
    "拒绝写入链接或特殊文件",
  );
  verify(stat || mode === "configure", "缺少根 .env");
  const existing = stat ? readFileSync(path, "utf8") : "";
  const keys = [...existing.matchAll(/^\s*(?:export\s+)?([\w.-]+)\s*=/gm)].map(
    (m) => m[1],
  );
  verify(keys.length === new Set(keys).size, "发现重复配置项，保留原文件");
  const values = parseEnv(existing);
  // A fresh read-only session may lack the port selected at setup. validate()
  // still checks every URL against the same local host, port, database and role.
  const port =
    process.env.COMPASS_BOOTSTRAP_PORT ??
    (mode === "check" && values.DATABASE_URL
      ? new URL(values.DATABASE_URL).port
      : "55432");
  verify(/^[1-9]\d{0,4}$/.test(port) && Number(port) <= 65535, "本机数据库端口无效");
  const selected = text.replaceAll(":55432/", ":" + port + "/");
  const template = parseEnv(selected);
  const missing = [...Object.keys(template), fixture].filter(
    (k) => !Object.hasOwn(values, k),
  );
  let next = existing;
  if (mode === "configure" && missing.length) {
    if (stat) {
      next += existing.endsWith("\n") ? "" : "\n";
      for (const k of missing) {
        if (k !== fixture) next += k + "=" + template[k] + "\n";
      }
    } else {
      next = selected.trimEnd() + "\n";
    }
    if (missing.includes(fixture))
      next += fixture + "=" + randomBytes(24).toString("hex") + "\n";
  }
  validate(parseEnv(next), template);
  if (next !== existing) {
    const tmp = mkdtempSync(join(base, ".env-tmp-"));
    try {
      const file = join(tmp, "settings");
      writeFileSync(file, next, { mode: 0o600, flag: "wx" });
      const current = lstatSync(path, { throwIfNoEntry: false });
      verify(
        stat
          ? current?.ino === stat.ino && readFileSync(path, "utf8") === existing
          : !current,
        "检测到并发修改，保留现有配置",
      );
      renameSync(file, path);
    } finally {
      rmSync(tmp, { recursive: true, force: true });
    }
  }
  if (mode === "configure" && lstatSync(path).mode & 0o077)
    chmodSync(path, 0o600);
  verify(!(lstatSync(path).mode & 0o077), "请收紧本地 .env 权限");
  console.log(JSON.stringify({ ok: true, added: missing, localOnly: true, port }));
}

try {
  run();
} catch (err) {
  console.error(
    JSON.stringify({
      ok: false,
      reason: err.safeReason || "请核对本地快照和配置格式",
    }),
  );
  process.exitCode = 1;
}
