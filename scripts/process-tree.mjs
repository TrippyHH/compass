import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";

/**
 * 解析 Windows PowerShell 绝对路径，避免子进程 PATH 被裁剪时找不到 powershell.exe。
 */
function windowsPowerShell() {
  const systemRoot = process.env.SystemRoot || process.env.WINDIR || "C:\\Windows";
  const candidate = path.join(
    systemRoot,
    "System32",
    "WindowsPowerShell",
    "v1.0",
    "powershell.exe",
  );
  return existsSync(candidate) ? candidate : "powershell.exe";
}

/**
 * 获取当前系统进程快照：
 * - Windows 使用 PowerShell Get-CimInstance Win32_Process 获取 PID/PPID/命令行；
 * - POSIX 继续使用 ps。
 */
export function processTable() {
  if (process.platform === "win32") {
    const script =
      "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; @(Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,CommandLine) | ConvertTo-Json -Compress";
    const result = spawnSync(
      windowsPowerShell(),
      ["-NoProfile", "-NonInteractive", "-Command", script],
      {
        encoding: "utf8",
        windowsHide: true,
        maxBuffer: 16 * 1024 * 1024,
      },
    );
    if (result.error || result.status !== 0)
      throw new Error("Cannot inspect local application processes");
    const raw = result.stdout.trim();
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    const items = Array.isArray(parsed) ? parsed : [parsed];
    return items.map((item) => ({
      pid: Number(item.ProcessId),
      parent: Number(item.ParentProcessId),
      status: "",
      command: String(item.CommandLine ?? ""),
    }));
  }
  const result = spawnSync("ps", ["-axo", "pid=,ppid=,stat=,command="], { encoding: "utf8" });
  if (result.status !== 0) throw new Error("Cannot inspect local application processes");
  return result.stdout.split("\n").flatMap((line) => {
    const match = line.trim().match(/^(\d+)\s+(\d+)\s+(\S+)\s+(.*)$/);
    return match
      ? [{ pid: Number(match[1]), parent: Number(match[2]), status: match[3], command: match[4] }]
      : [];
  });
}
export function descendants(table, roots) {
  const ids = new Set(roots);
  let size;
  do {
    size = ids.size;
    for (const row of table) if (ids.has(row.parent)) ids.add(row.pid);
  } while (ids.size !== size);
  return table.filter((row) => ids.has(row.pid));
}
export async function terminateProcesses(roots) {
  const owned = descendants(processTable(), roots);
  const live = () =>
    processTable().filter(
      (row) =>
        !row.status.startsWith("Z") &&
        owned.some((old) => old.pid === row.pid && old.command === row.command),
    );
  const signal = (rows, name) => {
    for (const row of rows.reverse()) {
      try {
        process.kill(row.pid, name);
      } catch (error) {
        if (error.code !== "ESRCH") throw error;
      }
    }
  };
  signal(live(), "SIGTERM");
  const deadline = Date.now() + 15000;
  while (live().length) {
    if (Date.now() > deadline) signal(live(), "SIGKILL");
    if (Date.now() > deadline + 5000) throw new Error("Application processes did not exit");
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
}
