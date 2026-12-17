import assert from "node:assert/strict";
import { mkdtemp, readFile, rename, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { renderReview } from "../../../../.agents/skills/my-design-to-html/scripts/render.mjs";
import { applyCourseReader } from "../../../../scripts/course-design/reader.mjs";
import { fieldGuide, columnGuide } from "./case-model.mjs";
import { figures, compact } from "./figures.mjs";
import { factory, examplePair } from "./factory.mjs";

const local = (path) => new URL(path, import.meta.url);
const read = (path) => readFile(local(path), "utf8");
const config = JSON.parse(await read("../edition.json"));
const guide = (await read("../" + config.guide))
  .replace("{{caseColumns}}", columnGuide)
  .replace("{{caseFields}}", fieldGuide);
const output = local("../" + config.output);
const staged = local("../" + config.output + "." + process.pid + ".tmp");
const scratch = await mkdtemp(join(tmpdir(), "compass-lesson-36-"));
const hints = {
  所属部门: "E1 · 受理时冻结组织关系",
  发起模式: "E1 · 取发送时的最终模式",
  技能选择: "E1 · 对齐技能 ID 与逐项来源",
  业务场景: "E6 · 按原话归类，允许补缺",
  提到指标: "E2 → E6 · 只看本轮是否点名",
  指标存在: "E2 → E6 · 核对当时的可见目录",
  可直接取数: "E2 → E6 · 逐目标查权限与绑定",
};
function fold(section, title, content) {
  const [first, ...rest] = title.split(" · ");
  const more = rest.join(" · ");
  const name = more ? first : title;
  const hint = hints[name] ? `<span class="hint36">${hints[name]}</span>` : "";
  return `<details class="technical"><summary><h4 id="${section}"><span>${name}</span>${hint}${more ? `<span class="detail-end">${more}</span>` : ""}</h4></summary><div class="explanation">${content}</div></details>\n`;
}
try {
  const charts = [];
  const markdown = guide.replace(/^\{\{(\w+)\}\}$/gm, (_, key) => {
    const fig = figures[key];
    assert.ok(fig, "图未定义 " + key);
    charts.push({ ...fig, narrow: compact[key] });
    return ["\x60\x60\x60diagram-svg " + fig.title, fig.svg, "\x60\x60\x60"].join("\n");
  });
  assert.equal(charts.length, Object.keys(figures).length);
  const temp = join(scratch, "edition.json");
  const shell = join(scratch, "reader.html");
  await writeFile(join(scratch, "guide.md"), markdown);
  await writeFile(
    temp,
    JSON.stringify({
      ...config,
      source: fileURLToPath(local("../" + config.source)),
      guide: "guide.md",
      output: "reader.html",
    }),
  );
  await renderReview(temp);
  let html = await applyCourseReader(await readFile(shell, "utf8"), config);
  // 技术阅读版只呈现图本身。索引保留图中文字，报文示例仍可逐段复制。
  html = html.replace(/<details class="source-details">[\s\S]*?<\/details>/g, "");
  html = html.replace(
    /(<script type="application\/json" id="document-data">)(.*?)(<\/script>)/s,
    (_, start, data, end) => {
      const payload = JSON.parse(data);
      payload.codes = payload.codes.map((s) => (s.startsWith("<svg") ? "" : s));
      payload.search = payload.search.filter((row) => !row.title.endsWith("· 图表源"));
      for (const row of payload.search)
        row.text = row.text.replace(/<svg[\s\S]*?<\/svg>/g, "").trim();
      charts.forEach(({ title, svg }, i) =>
        payload.search.push({
          id: "figure-" + i,
          title,
          text: [...svg.matchAll(/<text [^>]*>([^<]+)<\/text>/g)].map((m) => m[1]).join(" "),
        }),
      );
      return start + JSON.stringify(payload).replaceAll("<", "\\u003c") + end;
    },
  );
  html = html.replace(
    /<h4 id="(section-\d+)">([^<]+)<\/h4>([\s\S]*?)(?=<h[234] id=|<\/article>)/g,
    (_, id, title, content) => fold(id, title, content),
  );
  const guideButtons = `<div class="factory-tools">
    <span>选择模块，查看输入、产出和示例</span>
    <button type="button" class="plain-button" data-factory="source">跟一道题走完全程</button>
    <button type="button" class="plain-button" data-factory="report" data-review>从报告回查</button>
  </div>`;
  const dialog = `<dialog id="factory-dialog" aria-labelledby="factory-title">
    <div class="dialog-header">
      <span id="factory-progress"></span>
      <button type="button" class="plain-button" data-close>关闭</button>
    </div>
    <div class="factory-page" aria-live="polite">
      <h2 id="factory-title"></h2>
      <dl><dt>输入</dt><dd id="factory-input"></dd>
          <dt>产出</dt><dd id="factory-output"></dd></dl>
      <div class="factory-example">
        <strong>教学示例　上周销售额是多少？</strong>
        <p id="factory-example"></p>
        <table id="factory-pair">
          <caption>同题配对 · 展开专项查看判分依据</caption>
          <thead><tr><th>专项</th><th>基线 A</th><th>候选 B</th></tr></thead>
          <tbody>
            ${examplePair
              .map(
                ([name, a, b, passed, note], index) =>
                  `<tr>
                 <th scope="row"><button type="button" aria-expanded="false" aria-controls="pair-${index}">${name}</button></th>
                 <td>${a}</td><td>${passed ? b : "<b>" + b + "</b>"}</td>
               </tr>
               <tr id="pair-${index}" hidden><td colspan="3">${note}</td></tr>`,
              )
              .join("")}
          </tbody>
        </table>
      </div>
    </div>
    <div class="factory-nav"><button type="button" class="plain-button" id="factory-prev">← 上一步</button>
      <button type="button" class="plain-button" id="factory-next">下一步 →</button></div>
  </dialog>
  <script type="application/json" id="factory-data">${JSON.stringify(factory).replaceAll("<", "\\u003c")}</script>`;
  let n = 0;
  html = html.replace(/<div class="diagram-stage">/g, () => {
    const { narrow } = charts[n++];
    const rows = narrow
      .map(([name, description, key]) =>
        key
          ? `<li><button type="button" data-factory="${key}"><strong>${name} ↗</strong><span>${description}</span></button></li>`
          : `<li><strong>${name}</strong><span>${description}</span></li>`,
      )
      .join("");
    return `<ol class="mobile-diagram">${rows}</ol><div class="diagram-stage">`;
  });
  html = html.replace(
    /(<figure class="diagram" id="figure-0"[^>]*><div class="figure-bar"><span class="figure-label"><small>FIG. 01<\/small>)[^<]+<\/span>/,
    (_, prefix) => prefix + "评测工厂全景</span>" + guideButtons,
  );
  assert.ok(html.includes("data-review"));
  const [css, script] = await Promise.all([read("reader.css"), read("reader.js")]);
  html = html
    .replace(
      'class="search-trigger" type="button" data-search',
      'class="search-trigger" type="button" data-shortcut',
    )
    .replace("检索设计与代码", "检索图表、字段与接口")
    .replace("输入章节、类型或关键词…", "输入字段、接口或关键词…")
    .replace(
      ">检索文档</button></div></header>",
      '>检索文档</button><button type="button" class="plain-button" id="fold-all" aria-expanded="false">展开全部细节</button></div></header>',
    )
    .replaceAll(
      '<div class="diagram-stage">',
      '<div class="diagram-stage" tabindex="0" role="region" aria-label="可横向滚动的架构或流程图">',
    )
    .replace("</head>", () => `<style id="reading-36">${css}</style></head>`)
    .replace('<dialog id="search-dialog"', () => dialog + '<dialog id="search-dialog"')
    .replace("</body>", () => `<script>${script}</script></body>`);
  assert.ok(html.includes('id="fold-all"') && html.includes("data-shortcut"));
  assert.equal(html.match(/<details class="technical">/g).length, guide.match(/^#### /gm).length);
  assert.equal(html.match(/<figure class="diagram"/g).length, charts.length);
  assert.equal(html.match(/<g data-factory="/g).length, Object.keys(factory).length);
  assert.doesNotMatch(html, /\{\{\w+\}\}|<details class="source-details">/);
  await writeFile(staged, html, { flag: "wx" });
  await writeFile(local("../EVALOPS_FACTORY.svg"), figures.overview.svg + "\n");
  await rename(staged, output);
  console.log(fileURLToPath(output));
} finally {
  await rm(staged, { force: true });
  await rm(scratch, { recursive: true, force: true });
}
