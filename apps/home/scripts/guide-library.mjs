import { mkdir, readFile, readdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { marked } from "marked";

const source = path.resolve(import.meta.dirname, "../../../docs/guides");
const promptFile = "follow-along/AI跟课手册（纯Prompt版）.md";
const toPage = (file) => file.replaceAll("/", "-").replace(/\.md$/, ".html");

const groups = [
  [
    "开发环境搭建",
    [
      ["setup/software.md", "软件与开发工具", "检查工具版本，首次运行公共环境 Skill。"],
      ["setup/database.md", "数据库初始化", "选择本地实例，区分公共环境和个人工程。"],
      ["references/retail-data.md", "零售教学数据准备", "按练习场景选择样本库或受限查询库。"],
    ],
  ],
  [
    "开发配置",
    [
      [
        "references/model-providers.md",
        "模型接入与成本控制",
        "按课次选择模型，配置路由和调用预算。",
      ],
      [
        "references/database-isolation.md",
        "多工程与数据库隔离",
        "让多份练习使用各自的端口和数据库。",
      ],
      [
        "references/git-workflow.md",
        "Git 与检查点管理",
        "手动准备工程，区分代码起点、规格和完成标签。",
      ],
      ["references/integration.md", "逐课联调配置", "按课号查找联调所需的服务、数据和配置。"],
    ],
  ],
  [
    "可选学习方式",
    [
      [promptFile, "纯 Prompt 跟课手册", "按进度选择并复制 17 份 Prompt，随时切回 Skill。"],
      [
        "follow-along/assets/skills/compass-prepare/references/requirements.md",
        "从课程 PRD 到个人方案",
        "结合自己的工程，梳理需求和设计取舍。",
      ],
    ],
  ],
  [
    "常见问题与排障",
    [
      [
        "references/troubleshooting.md",
        "跟课常见问题",
        "找不到 Skill、准备记录冲突或测试跳过时，从这里排查。",
      ],
    ],
  ],
];

// Keep old bookmarks usable without maintaining a second set of instructions.
const aliases = {
  "setup-README": "setup-software.html",
  "follow-along-连续跟课手册": "references-git-workflow.html",
  "follow-along-按课选练手册": "references-git-workflow.html",
  "follow-along-从需求开始开发": "../lessons/index.html",
  "follow-along-从技术方案开始开发": "../lessons/index.html",
  "references-comparison": "../lessons/index.html",
  "follow-along-assets-README": "../index.html",
  "follow-along-assets-skills-README": "../index.html",
  "follow-along-assets-prompts-README": toPage(promptFile),
};

async function promptManual() {
  const dir = path.join(source, "follow-along/assets/prompts");
  const index = (await readFile(path.join(dir, "README.md"), "utf8"))
    .replace(/^# .*/, "# 纯 Prompt 跟课手册")
    .replace(/\]\((\d{2}[A-Z]?)-[^)]+\.md\)/g, (_, id) => "](#" + id.toLowerCase() + ")");
  const names = (await readdir(dir)).filter((x) => /^\d.*\.md$/.test(x)).sort();
  const entries = await Promise.all(
    names.map(async (name) => {
      const body = await readFile(path.join(dir, name), "utf8");
      return (
        "## " +
        name.slice(0, -3).replace("-", "\n\n**") +
        "**" +
        "\n\n```text\n" +
        body.trim() +
        "\n```\n"
      );
    }),
  );
  return [index, ...entries].join("\n");
}

export async function prepareLibrary(dest, sync) {
  const dir = path.join(dest, "library");
  await mkdir(dir, { recursive: true });
  const manual = await promptManual();
  if (sync) await writeFile(path.join(source, promptFile), manual);
  await writeFile(path.join(dest, path.basename(promptFile)), manual);
  const lessons = JSON.parse(
    await readFile(path.join(import.meta.dirname, "../src/lib/lesson-resources.json"), "utf8"),
  );
  const pages = groups.flatMap(([, entries]) => entries.map(([file]) => file));
  for (const { guide } of lessons) {
    if (!guide) continue;
    const file = guide.source.slice("docs/guides/".length);
    if (guide.href !== "/follow-along/library/" + toPage(file))
      throw new Error("Invalid guide path: " + guide.source);
    pages.push(file);
  }
  const template = await readFile(path.join(import.meta.dirname, "guide-library.html"), "utf8");
  const write = (file, title, body) =>
    writeFile(
      path.join(dir, file),
      template.replace("{{title}}", () => title).replace("{{content}}", () => body),
    );
  for (const file of pages) {
    const md = file === promptFile ? manual : await readFile(path.join(source, file), "utf8");
    const title = md.split("\n")[0].replace(/^# /, "");
    let html = marked
      .parse(md)
      .replace(
        /<h2>(\d{2}[A-Z]?)<\/h2>\s*<p><strong>([^<]+)<\/strong><\/p>/g,
        (_, id, label) => '<h2 id="' + id.toLowerCase() + '">' + id + " · " + label + "</h2>",
      )
      .replace(/href="([^"]+)"/g, (match, href) => {
        if (/^(#|[a-z]+:)/i.test(href)) return match;
        const [link, hash] = decodeURI(href).split("#");
        const target = path.posix.normalize(path.posix.join(path.posix.dirname(file), link));
        if (pages.includes(target)) return 'href="' + toPage(target) + '"';
        if (["README.md", "follow-along/README.md"].includes(target)) return 'href="../index.html"';
        if (target === "lessons/README.md") return 'href="../lessons/index.html"';
        if (target.startsWith("lessons/lesson-"))
          return 'href="../' + target.replace(".md", ".html") + '"';
        if (target === "setup/README.md") return 'href="setup-software.html"';
        const repoPath = path.posix.normalize("docs/guides/" + target);
        return (
          'href="https://github.com/shanggqm/compass/blob/main/' +
          repoPath +
          (hash ? "#" + hash : "") +
          '"'
        );
      });
    if (file === promptFile) {
      html = html
        .replace("<h1>", '<h1 id="prompts">')
        .replaceAll("</pre>", '</pre><a class="back" href="#prompts">↑ 返回 Prompt 目录</a>');
    }
    await write(toPage(file), title, html);
  }
  for (const [old, href] of Object.entries(aliases)) {
    await writeFile(
      path.join(dir, old + ".html"),
      `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>跟随开发</title><meta http-equiv="refresh" content="0;url=${href}"><a href="${href}">查看新版手册</a></html>`,
    );
  }
  const directory = groups
    .map(
      ([title, entries], i) =>
        `<section><h2><span>0${i + 1}</span>${title}</h2><ul class="directory">${entries.map(([file, label, detail]) => `<li><a href="${toPage(file)}"><strong>${label}</strong><small>${detail}</small></a></li>`).join("")}</ul></section>`,
    )
    .join("");
  await write(
    "index.html",
    "开发环境与常见问题",
    '<h1>开发环境与常见问题</h1><p>第一次准备环境，从软件与开发工具开始。已有可用工程，直接<a href="../lessons/index.html">查看逐课手册</a>。</p>' +
      directory,
  );
}
