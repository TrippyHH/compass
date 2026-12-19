import { existsSync, statSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const WINDOWS_CMD_EXT = /\.(cmd|bat)$/i;
const HAS_EXTENSION = /\.[^\\/]+$/;

function isExistingFile(filePath) {
  try {
    return existsSync(filePath) && statSync(filePath).isFile();
  } catch {
    return false;
  }
}

/**
 * 按 Windows 命令行（CreateProcess / cmd.exe）规则转义单个参数。
 * 避免使用 shell: true（Node 24 会触发 DEP0190 警告，且容易破坏包含空格/中文的路径）。
 */
function quoteCmdArg(value) {
  const text = String(value);
  if (!text.length) return '""';
  if (!/[\s"&|<>^()%!]/.test(text)) return text;
  // 在双引号内转义反斜杠与双引号，确保带空格、中文或特殊字符的参数原样传递。
  return `"${text.replace(/(\\*)"/g, '$1$1\\"').replace(/(\\+)$/, "$1$1")}"`;
}

/**
 * 在 Windows 上根据 PATH 与 PATHEXT 解析可执行文件路径（例如 pnpm -> pnpm.cmd）。
 */
function findWindowsExecutable(command, env = process.env) {
  const pathextRaw = env.PATHEXT ?? env.Pathext ?? ".COM;.EXE;.BAT;.CMD";
  const extensions = pathextRaw
    .split(";")
    .map((ext) => ext.trim())
    .filter(Boolean);
  const candidates = [];

  if (command.includes("\\") || command.includes("/")) {
    candidates.push(command);
    if (!HAS_EXTENSION.test(command)) {
      for (const ext of extensions) candidates.push(command + ext);
    }
  } else {
    const pathValue = env.PATH ?? env.Path ?? "";
    const dirs = pathValue.split(path.delimiter).filter(Boolean);
    for (const dir of dirs) {
      const base = path.join(dir, command);
      if (HAS_EXTENSION.test(command)) {
        candidates.push(base);
      } else {
        for (const ext of extensions) candidates.push(base + ext);
      }
      // 保留无扩展名兜底，避免极少数自定义路径漏匹配。
      candidates.push(base);
    }
  }

  return candidates.find(isExistingFile) ?? null;
}

/**
 * 跨平台解析待执行的命令与参数：
 * - POSIX 平台直接原样透传；
 * - Windows 平台对 .cmd/.bat 脚本通过 cmd.exe /d /s /c 包装，解决 ENOENT / EINVAL 问题；
 * - Windows 平台对 .exe/.com 可执行文件保持直连，不额外套壳。
 */
export function resolveCommand(command, args = [], env = process.env) {
  if (process.platform !== "win32") {
    return { command, args, options: {} };
  }
  const resolved = findWindowsExecutable(command, env) ?? command;
  if (WINDOWS_CMD_EXT.test(resolved)) {
    const line = [resolved, ...args].map(quoteCmdArg).join(" ");
    const comspec = env.ComSpec || env.COMSPEC || "cmd.exe";
    return {
      command: comspec,
      args: ["/d", "/s", "/c", `"${line}"`],
      options: { windowsVerbatimArguments: true },
    };
  }
  return { command: resolved, args, options: {} };
}

/**
 * 跨平台判断当前模块是否为 Node 进程入口脚本。
 * Windows 下路径可能存在盘符大小写或分隔符差异，需归一化后再比较。
 */
export function isMainModule(metaUrl, entry = process.argv[1]) {
  if (!entry) return false;
  const resolvedEntry = path.resolve(entry);
  const resolvedModule = path.resolve(fileURLToPath(metaUrl));
  if (process.platform === "win32") {
    return resolvedEntry.toLowerCase() === resolvedModule.toLowerCase();
  }
  return resolvedEntry === resolvedModule;
}
