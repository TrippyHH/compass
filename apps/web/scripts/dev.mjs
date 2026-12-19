import { execFileSync, spawn } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { existsSync, realpathSync } from "node:fs";
import path from "node:path";
import { setTimeout } from "node:timers/promises";

const directory = realpathSync(fileURLToPath(new URL("..", import.meta.url)));
const args = process.argv.slice(2);
let port = process.env.PORT ?? "8100";
for (let i = 0; i < args.length; i++) {
  if (args[i] === "--port" || args[i] === "-p") port = args[++i];
  else if (args[i].startsWith("--port=")) port = args[i].slice(7);
}
if (!/^\d+$/.test(port ?? "") || Number(port) < 1024 || Number(port) > 65535)
  throw new Error("Web development port must be between 1024 and 65535.");

const pids = new Set();
if (process.platform === "win32") {
  // Windows 下没有 lsof/ps，改用 PowerShell 查询端口监听进程与残留的当前目录 Next 开发进程。
  const systemRoot = process.env.SystemRoot || process.env.WINDIR || "C:\\Windows";
  const psCandidate = path.join(
    systemRoot,
    "System32",
    "WindowsPowerShell",
    "v1.0",
    "powershell.exe",
  );
  const powershell = existsSync(psCandidate) ? psCandidate : "powershell.exe";
  const portNum = Number(port);
  // PowerShell 单引号字面量不会转义反斜杠，仅需将内部单引号翻倍。
  const dirLiteral = `'${directory.toLowerCase().replaceAll("'", "''")}'`;
  const psScript = `
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $dir = ${dirLiteral}
    $list = @()
    $conns = Get-NetTCPConnection -LocalPort ${portNum} -State Listen -ErrorAction SilentlyContinue
    if ($conns) { $list += $conns | ForEach-Object { [int]$_.OwningProcess } }
    $procs = Get-CimInstance Win32_Process -Filter "Name = 'node.exe'" -ErrorAction SilentlyContinue
    if ($procs) {
      foreach ($p in $procs) {
        $cmd = [string]$p.CommandLine
        if ($cmd) {
          $lower = $cmd.ToLowerInvariant()
          if ($lower.Contains($dir) -and $lower.Contains('next') -and $lower.Contains('dev')) {
            $list += [int]$p.ProcessId
          }
        }
      }
    }
    @($list | Where-Object { $_ -gt 0 } | Sort-Object -Unique) | ConvertTo-Json -Compress
  `;
  const raw = execFileSync(powershell, ["-NoProfile", "-NonInteractive", "-Command", psScript], {
    encoding: "utf8",
    stdio: ["ignore", "pipe", "pipe"],
    windowsHide: true,
  }).trim();
  if (raw) {
    const parsed = JSON.parse(raw);
    for (const pid of Array.isArray(parsed) ? parsed : [parsed]) pids.add(Number(pid));
  }
} else {
  function lsof(lsofArgs) {
    try {
      return execFileSync("lsof", lsofArgs, {
        encoding: "utf8",
        stdio: ["ignore", "pipe", "pipe"],
      });
    } catch (error) {
      if (error.status === 1) return "";
      throw error;
    }
  }
  for (const pid of lsof(["-t", `-iTCP:${port}`, "-sTCP:LISTEN"])
    .trim()
    .split(/\s+/)
    .filter(Boolean)
    .map(Number)) {
    pids.add(pid);
  }
  // Next also locks its output directory, even when the old instance uses another port.
  for (const line of execFileSync("ps", ["-axo", "pid=,comm="], { encoding: "utf8" }).split("\n")) {
    const match = line.trim().match(/^(\d+)\s+.*next-server/);
    if (!match) continue;
    const pid = Number(match[1]);
    if (
      lsof(["-a", "-p", String(pid), "-d", "cwd", "-Fn"])
        .split("\n")
        .includes(`n${directory}`)
    )
      pids.add(pid);
  }
}
function alive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    if (error.code === "ESRCH") return false;
    throw error;
  }
}
for (const pid of pids) {
  if (pid === process.pid) throw new Error("Refusing to stop the launcher itself.");
  if (!alive(pid)) continue;
  console.log(`Stopping process ${pid} before starting Web on port ${port}.`);
  process.kill(pid, "SIGTERM");
}
for (let i = 0; i < 50 && [...pids].some(alive); i++) await setTimeout(100);
for (const pid of pids) if (alive(pid)) process.kill(pid, "SIGKILL");
for (let i = 0; i < 30 && [...pids].some(alive); i++) await setTimeout(100);
if ([...pids].some(alive)) throw new Error("Previous Web process did not exit.");
const require = createRequire(import.meta.url);
const child = spawn(
  process.execPath,
  [
    require.resolve("next/dist/bin/next"),
    "dev",
    "--hostname",
    "127.0.0.1",
    ...args,
    "--port",
    port,
  ],
  {
    cwd: directory,
    env: process.env,
    stdio: "inherit",
  },
);
for (const signal of ["SIGINT", "SIGTERM"]) process.on(signal, () => child.kill(signal));
child.on("error", (error) => {
  console.error(error);
  process.exitCode = 1;
});
child.on("exit", (code, signal) => {
  process.exitCode = code ?? (signal === "SIGINT" ? 130 : 143);
});
