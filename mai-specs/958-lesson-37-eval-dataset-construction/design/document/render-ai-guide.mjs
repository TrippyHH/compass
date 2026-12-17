import { execFileSync } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { renderCourseEdition } from "../../../../scripts/course-design/reader.mjs";

// 提示词按自然语言排版，源码和命令继续使用课程阅读器的等宽样式。
function formatPrompts(html) {
  const styles = `<style>
    .document .prompt { background: var(--surface); color: var(--ink); border-color: var(--line); }
    .prompt .code-bar { background: var(--soft); border-color: var(--line); flex-wrap: nowrap; }
    .prompt .code-bar > span { color: var(--green); font: 600 15px/1.55 var(--sans); }
    .prompt .code-tools button { background: var(--surface); color: var(--green); border-color: var(--line); }
    .prompt pre { padding: 16px; max-height: none; }
    .prompt pre > code { min-width: 0; font: 15px/1.9 var(--sans); }
    .prompt .line-num { display: none; }
    .prompt .code-line { padding-right: 0; min-height: 1em; }
    .prompt .line-content { white-space: pre-wrap; overflow-wrap: anywhere; }
  </style>`;
  return html
    .replace("</head>", styles + "</head>")
    .replace(/<div class="code-block" id="code-\d+">.*?<\/div><\/div><pre/gu, (bar) => {
      if (!/<span>(?:\d{2} · |模板)[^<]+ · text \/ \d+ LINES<\/span>/u.test(bar)) return bar;
      return bar
        .replace('class="code-block"', 'class="code-block prompt"')
        .replace(/ · text \/ \d+ LINES/u, "")
        .replace("复制代码", "复制提示词");
    });
}

// 让课程阅读器接管标题和导语。仓库内的资料链接只在 Markdown 页头展示。
const source = fileURLToPath(new URL("../AI_DATASET_GUIDE.md", import.meta.url));
const markdown = await readFile(source, "utf8");
const header = /^# 第 37 课｜(.+)\n\n(.+)\n\n\[.+\n\n(?=## )/u.exec(markdown);
if (!header) throw new Error("请核对指南的标题、导语与资料导航。");
const directory = await mkdtemp(join(tmpdir(), "compass-lesson37-guide-"));
try {
  const guide = join(directory, "guide.md");
  const edition = join(directory, "edition.json");
  const config = {
    lesson: 37,
    title: header[1],
    subtitle: header[2],
    brand: "Compass",
    label: "评测集构建指南",
    source,
    guide,
    output: source.replace(/\.md$/u, ".html"),
  };
  await writeFile(guide, markdown.slice(header[0].length));
  await writeFile(edition, JSON.stringify(config));
  const file = await renderCourseEdition(edition);
  await writeFile(file, formatPrompts(await readFile(file, "utf8")));
  execFileSync("pnpm", ["exec", "prettier", "--write", "--ignore-path", "/dev/null", file], {
    stdio: "inherit",
  });
} finally {
  await rm(directory, { recursive: true, force: true });
}
