import { mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import resources from "../src/lib/lesson-resources.json" with { type: "json" };
import { marked } from "marked";

const root = path.resolve(import.meta.dirname, "../../../docs/guides");
const read = (file) => readFile(path.join(import.meta.dirname, file), "utf8");
const groups = [
  [14, "模型工程"],
  [20, "Agent 运行系统"],
  [26, "上下文工程"],
  [31, "工具与 Skill"],
  [35, "长期记忆"],
  [99, "EvalOps"],
];
const group = (n) => groups.find(([last]) => last >= n)[1];
const escape = (s) =>
  s
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
function fill(template, values) {
  return template.replace(/{{(\w+)}}/g, (_, k) => {
    if (values[k] == null) throw Error("缺少模板字段 " + k);
    return values[k];
  });
}
export async function catalog() {
  const data = await readFile(path.join(root, "lessons/lessons.json"), "utf8");
  const rows = JSON.parse(data);
  for (const [i, x] of rows.entries()) {
    if (
      x.number !== 11 + i ||
      !x.title ||
      !x.background ||
      !x.goals.length ||
      x.baseTag !== (i ? rows[i - 1].completedTag : "v0.0.1")
    )
      throw Error("请核对课次与起点 " + x.number);
    if (
      x.completedTag &&
      !new RegExp("^compass/L" + x.number + "-complete(-r[0-9]+)?$").test(x.completedTag) &&
      !new RegExp("^lesson-" + x.number + "-checkpoint-[0-9]{8}(-r[0-9]+)?$").test(x.completedTag)
    )
      throw Error("完成标签与课号不匹配 " + x.number);
  }
  return { rows, data };
}

function guide(template, row) {
  const { number: n, title, background, goals, baseTag, completedTag } = row;
  const first = n === 11;
  const intro = first
    ? "两种工程都从 `v0.0.1` 脚手架起步。"
    : baseTag
      ? "选练从第 " + (n - 1) + " 课完成标签开分支，连续跟课接着自己的代码做。"
      : "上一课暂无公开完成标签，请在已有工程上继续，先核对上一课进度。";
  const body = template.replace(/{{#selective}}\n([\s\S]*?){{\/selective}}\n/g, (_, text) =>
    baseTag ? text : "",
  );
  const guidePage = resources.find((lesson) => lesson.number === n)?.guide;
  const reference = guidePage
    ? `[${guidePage.title}](../${guidePage.source.slice("docs/guides/".length)})`
    : "";
  return fill(body, {
    reference: !reference
      ? ""
      : n === 36
        ? `按${reference}检查真实任务入库、重复保存、特征筛选和撤权后的访问。`
        : `完成本课开发后，需要联调时可查看课程资料中的${reference}。`,
    n,
    title,
    baseTag,
    goals: background + "\n\n" + goals.map((g) => "- **" + g.module + "**" + g.task).join("\n"),
    choice: baseTag ? "先选工程 A/B" : "沿用 A 连续跟课",
    start: intro,
    continuousTitle: first ? "从脚手架开始" : "接着自己的第 " + (n - 1) + " 课做",
    continuousCommand: first
      ? "从第 11 课开始连续跟课。"
      : "沿用 compass-mine，继续第 " + n + " 课。",
    personalStart: first
      ? "首次在 `compass-mine` 从 `v0.0.1` 创建个人分支，已有进度直接复用"
      : "代码应保留在你上次停下的位置",
    personalPrompt: first
      ? "从第 11 课开始连续跟课。请用 https://github.com/shanggqm/compass.git 建立或复用 compass-ref，首次用 v0.0.1 初始化独立的 compass-mine 和 my-practice 分支，不绑定老师远端。保留已有进度，准备依赖并跑起点回归。"
      : "我要在 compass-mine 继续第 " +
        n +
        " 课。请保留当前分支和改动，核对上次进度并重跑已有回归。",
    snapshot: `从本课固定的主线提交${n === 13 ? "仅提取技术方案中的需求依据和验收内容，保存为 REQUIREMENTS.md" : "取需求、原型和附件，保留相对路径"}，放在本地忽略的 course-context/L${n}/提交短号/，短号取主线提交号前 12 位。`,
    designPrompt:
      n === 13
        ? "沿用准备时提取的需求和验收内容建立个人 PRD，从固定的主线提交补齐技术方案。"
        : "从该主线提交补齐课程背景、完整 spec 和 design。" +
          (first ? "第 11 课以 TECH_DESIGN.v2.md 为主方案。" : ""),
    materials:
      n === 13
        ? "第 13 课由工具从技术方案摘取需求和验收内容。"
        : "有原型和配图时，按原目录查看附件。",
    prd: "spec/PRD.md",
    design: "design/TECH_DESIGN.md",
    compare: completedTag
      ? "开发后用 04A 对照老师的 `" + completedTag + "`，采纳修改后用 04B 复测。"
      : "开发后用 04A 在固定主线提交中对照本课相关实现，留意后续课程带来的变化。",
  }).replace(/\n{3,}/g, "\n\n");
}

const labels = [
  "准备工程",
  "创建个人需求",
  "SDD 开发流程",
  "执行验收",
  "保存个人检查点",
  "暂停与恢复",
];
function prototypeViewer(n) {
  const prototypes = resources
    .find((lesson) => lesson.number === n)
    ?.artifacts.filter((item) => item.id.endsWith("-prototype"))
    .map(({ title, href }) => ({
      label: escape(title.replace(/^第 \d+ 课 · /, "").replace(/( · )?交互原型$/, "")),
      src: "../.." + escape(href),
    }));
  if (!prototypes?.length) return "";
  const first = prototypes[0];
  const chooser =
    prototypes.length === 1
      ? `<strong>${first.label}</strong>`
      : `<select aria-label="选择产品原型">${prototypes
          .map(({ label, src }) => `<option value="${src}">${label}</option>`)
          .join("")}</select>`;
  return `<div class="prototype">
    <div class="prototype-tools">${chooser}
      <button type="button" class="expand">全屏查看</button>
    </div>
    <div class="prototype-stage"><iframe title="${first.label}交互原型" src="${first.src}" loading="lazy" allowfullscreen></iframe></div>
  </div>`;
}

// Use the lesson number as a stable phase so the illustration never shifts on reload.
function banner(n) {
  const phase = n * 2.4;
  const hue = 154 + Math.round(22 * Math.cos(phase));
  const lines = Array.from({ length: 18 }, (_, i) => {
    const t = i / 17;
    const y = (angle) => Math.round(50 + 42 * Math.sin(phase + angle + t * 1.6));
    const d = `M-20 ${y(0)} C300 ${-70 + 180 * t} 440 ${y(2)} 720 ${y(3)} S1120 ${160 - 210 * t} 1460 ${y(5)}`;
    return `<path d="${d}" vector-effect="non-scaling-stroke"/>`;
  }).join("");
  const dots = Array.from({ length: 42 }, (_, i) => {
    const x = (i * 61.803 + n * 7) % 100;
    const y = Math.round(50 + 38 * Math.sin(i * 7 + phase));
    return `<circle cx="${x.toFixed(2)}%" cy="${y}" r="${i % 5 === 0 ? 2 : 1}" />`;
  }).join("");
  return `<svg class="banner" width="100%" height="100" aria-hidden="true" style="--hue:${hue}">
    <svg width="100%" height="100" viewBox="0 0 1440 100" preserveAspectRatio="none" fill="none" stroke="currentColor" stroke-opacity=".22" stroke-width=".8">${lines}</svg>
    <g fill="currentColor" opacity=".36">${dots}</g>
  </svg>`;
}

function render(template, markdown, row, rows) {
  const { number: n, title, baseTag } = row;
  const [, goals, ...chapters] = markdown.split(/^## /m);
  if (chapters.length !== labels.length) throw Error("请核对章节 " + n);
  const nav = labels
    .map((l, i) => '<a href="#s' + (i + 1) + '"><small>0' + (i + 1) + "</small>" + l + "</a>")
    .join("");
  const article = chapters
    .map((s, i) => {
      const body = marked
        .parse("## " + s)
        .replaceAll("<table>", '<div class="scroll"><table>')
        .replaceAll("</table>", "</table></div>")
        .replace(
          /<h3>([ABXY]) · ([^<]+)<\/h3>([\s\S]*?)(?=<h3>)/g,
          '<div class="route" data-route="$1"><h3>$1 · $2</h3>$3</div>',
        )
        .replace(/<h2>0(\d) /, "<h2><small>0$1</small> ")
        .replace(
          /<li><input ([^>]+)> ([^<]+)<\/li>/g,
          '<li class="done"><label><input type="checkbox"><span>$2</span></label></li>',
        )
        .replaceAll(
          'href="../follow-along/README.md"',
          'download href="../compass-follow-along.zip"',
        );
      return '<section id="s' + (i + 1) + '">' + body + "</section>";
    })
    .join("");
  const neighbors = rows
    .filter((x) => Math.abs(x.number - n) === 1)
    .map(
      (x) =>
        '<a href="lesson-' +
        x.number +
        '.html">' +
        (x.number < n ? "上一课" : "下一课") +
        " · " +
        x.number +
        "</a>",
    )
    .join("　");
  return fill(template, {
    n,
    title: escape(title),
    group: group(n),
    banner: banner(n),
    prototype: prototypeViewer(n),
    nav,
    article,
    objectives: marked.parse("## " + goals.split("第一次练")[0]),
    availability: baseTag ? "checked" : "disabled",
    defaultRoute: n === 11 || !baseTag ? "AX" : "BX",
    selectText: baseTag ? "B　按课选练" : "B　暂无起点",
    mineLabel: n === 11 ? "初始脚手架" : "接着个人进度",
    baseLabel: n === 11 ? "初始脚手架" : "第 " + (n - 1) + " 课完成版",
    notice: baseTag
      ? ""
      : '<p class="notice">第 ' +
        (n - 1) +
        " 课暂无公开检查点，请沿用个人工程，或回目录选择可独立选练的课程。</p>",
    neighbors:
      neighbors +
      '　<a href="lesson-' +
      n +
      '.md" download>下载 Markdown</a>　<a href="../index.html">跟随开发手册</a>',
  });
}

export async function generateGuides(dest, rows, sync = false) {
  const [template, reader, index] = await Promise.all(
    ["lesson-guide.md.tpl", "lesson-reader.html", "lesson-index.html"].map(read),
  );
  const dir = path.join(dest, "lessons");
  await mkdir(dir, { recursive: true });
  const source = path.join(root, "lessons");
  let list =
    "# 逐课跟随开发手册\n\n[返回总指南](../README.md) · [跟课工具包](../follow-along/README.md)\n\n连续跟课沿用个人代码。选练只用前置标签，规格固定老师 main 提交，完成标签仅供开发后对照。\n";
  let cards = "";
  let last = "";
  for (const row of rows) {
    const { number: n, title, baseTag, completedTag } = row;
    if (last !== group(n)) {
      last = group(n);
      list += "\n## " + last + "\n\n";
      cards += "<h2>" + last + "</h2>";
    }
    const name = "lesson-" + n;
    const md = guide(template, row);
    list +=
      "- [第 " +
      n +
      " 课 · " +
      title +
      "](" +
      name +
      ".md) · " +
      (baseTag ? "选练起点 `" + baseTag + "`" : "连续跟课") +
      (completedTag ? " · 对照 `" + completedTag + "`" : "") +
      "\n";
    cards +=
      '<a class="lesson" href="' +
      name +
      '.html" data-selective="' +
      !!baseTag +
      '"><b>' +
      n +
      "</b><span>" +
      escape(title) +
      "</span><small>" +
      (baseTag ? "可选练" : "连续跟课") +
      "</small><i>→</i></a>";
    if (sync) await writeFile(path.join(source, name + ".md"), md);
    const supplement = resources.find((lesson) => lesson.number === n)?.guide;
    let published = md.replace(
      "../references/integration.md",
      "../library/references-integration.html",
    );
    if (supplement) {
      published = published.replace(
        "../" + supplement.source.slice("docs/guides/".length),
        "../" + supplement.href.slice("/follow-along/".length),
      );
    }
    await writeFile(
      path.join(dir, name + ".md"),
      published.replace("../follow-along/README.md", "../compass-follow-along.zip"),
    );
    await writeFile(path.join(dir, name + ".html"), render(reader, published, row, rows));
  }
  if (sync) await writeFile(path.join(source, "README.md"), list);
  await writeFile(
    path.join(dir, "index.html"),
    fill(index, { cards, count: rows.length, selectable: rows.filter((r) => r.baseTag).length }),
  );
}
