import assert from "node:assert/strict";
import { mkdtemp, readFile, rename, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { renderReview } from "../../../../.agents/skills/my-design-to-html/scripts/render.mjs";
import { applyCourseReader } from "../../../../scripts/course-design/reader.mjs";
import {
  dictionaryVersion,
  feasibility,
  levels,
  registry,
} from "../../../../apps/web/src/contracts/evalops-registry.ts";

const local = (name) => new URL(name, import.meta.url);
const read = (name) => readFile(local(name), "utf8");
const config = JSON.parse(await read("edition.json"));
const source = await read(config.source);
const esc = (s) =>
  String(s)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
const rows = (header) => {
  const lines = source.split("\n");
  const start = lines.findIndex((line) => line.startsWith("| " + header));
  assert.ok(start >= 0, "缺少表格 " + header);
  const result = [];
  for (let i = start + 2; lines[i]?.startsWith("|"); i++)
    result.push(
      lines[i]
        .slice(1, -1)
        .split("|")
        .map((cell) => cell.trim().replaceAll("`", "")),
    );
  return result;
};
const tiers = Object.keys(levels);
const groups = Object.groupBy(registry, (f) => f.level);
const count = (fields, key) => fields.filter((f) => f[key]).length;
const stats = (fields) => [
  fields.length,
  ...["filterable", "aggregatable", "annotatable"].map((key) => count(fields, key)),
];
assert.equal(dictionaryVersion, 2);
assert.deepEqual(stats(registry), [87, 27, 17, 1]);
assert.deepEqual(
  tiers.map((l) => groups[l].length),
  rows("等级").map((r) => Number(r[1])),
);
assert.deepEqual(
  groups.P0.map((f) => [f.group, f.name, f.path, f.question]),
  rows("分组"),
  "核对核心特征与注册表",
);
const copy = {
  P0: [
    "日常选题与比较",
    "哪些用户的任务更容易被误解？",
    "候选库先用 5 个常用条件和 8 个指标条件选题。其余 7 项由评测集按题设复核，缺少判断时保留未知。",
  ],
  P1: [
    "按需细分样本",
    "同类任务的差异出在哪里？",
    "例如比较看板页与聊天页发起的任务，再按设备或提交的技能细分。任务族用于把同源题放在同一组，避免跨组重复。",
  ],
  P2: [
    "授权、回查与诊断",
    "这道题从哪里来，最终交付了什么？",
    "租户、工作区和来源修订是入库必查项。用户要求与实际动作、交付回执分开保存。辅助字段中有 7 项可以筛选，4 项可以看分布。",
  ],
  P3: [
    "本期暂缓采集",
    "哪些细分暂时可以省下？",
    "优先用部门、设备类型、主要业务域和任务难度比较样本。以下条目只保留评审结论，首期不新增采集，也不参与标注、分布或完整性计算。",
  ],
};
function stack(index) {
  return `<svg aria-hidden="true" viewBox="0 0 48 50" width="44" height="46">${[3, 2, 1, 0].map((k) => `<path transform="translate(0 ${k * 9})" d="M24 2 46 12 24 22 2 12Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" class="${index === k ? "accent" : "plane"}"/>`).join("")}</svg>`;
}
function tabSet(label, tabs, className) {
  return `<div class="${className}"><div role="tablist" aria-label="${label}">${tabs.map(({ id, title }, i) => `<button type="button" id="tab-${id}" role="tab" aria-selected="${!i}" tabindex="${i ? -1 : 0}" aria-controls="${id}">${title}</button>`).join("")}</div>
    ${tabs.map(({ id, body }, i) => `<section id="${id}" role="tabpanel" aria-labelledby="tab-${id}" ${i ? "hidden" : ""}>${body}</section>`).join("")}</div>`;
}
const coreSections = { 常用: "常用筛选", 指标: "指标与口径", review: "评测集复核" };
function fieldGroups(level) {
  const by = Object.groupBy(groups[level], (f) =>
    level === "P0" ? coreSections[f.filter?.group ?? "review"] : f.group,
  );
  const order = level === "P0" ? Object.values(coreSections) : Object.keys(by);
  return order
    .map(
      (name) => `<div class="field-group"><strong>${name} <small>${by[name].length}</small></strong>
    <div>${by[name].map((f) => `<button type="button" aria-haspopup="dialog" data-field="${f.key}" data-group="${esc(f.group)}">${esc(f.name)}</button>`).join("")}</div></div>`,
    )
    .join("");
}
const grouping = `<div class="grouping" role="group" aria-label="核心特征分组方式">
  <button type="button" id="by-stage" aria-pressed="true">按使用环节</button>
  <button type="button" id="by-topic" aria-pressed="false">按评测维度</button>
</div>`;
const chooser = tabSet(
  "评测价值等级",
  tiers.map((level, i) => {
    const [use, title, reason] = copy[level];
    return {
      id: level,
      title: `${stack(i)}<span><b>${level} ${levels[level][0]}</b><small>${use}</small></span><span class="quantity">${groups[level].length}<small> 项</small></span>`,
      body: `<div class="rationale"><div><strong>${title}</strong>${level === "P0" ? grouping : ""}</div><p>${reason}</p></div>
      <div class="field-list">${fieldGroups(level)}</div>
      <div class="hint">点选字段查看判定规则与取值<span>可用 ⌘ / Ctrl + K 检索全部 87 项</span></div>`,
    };
  }),
  "levels",
);
const index = tiers.map((id) => ({
  id,
  title: id + " " + levels[id][0] + " · " + copy[id][0],
  text: copy[id].slice(1).join(" "),
}));
function detail(f) {
  const uses =
    [f.filterable && "筛选", f.aggregatable && "分布", f.annotatable && "缺少场景时可补选一项"]
      .filter(Boolean)
      .join("、") || "仅查看";
  const entries = [
    ["字段路径", f.path],
    ["数据类型", f.type],
    ["本课操作", uses + (f.filter?.title ? "（筛选名为“" + f.filter.title + "”）" : "")],
    ["当前采集", f.collection],
    ["接入前评审", f.status + " · " + feasibility[f.status]],
    ["来源说明", f.source],
  ];
  if (f.dynamic)
    entries.push([
      "动态取值",
      "按工作区授权和来源校验后，从可用候选的冻结值去重。离线文档仅提供定义。",
    ]);
  const options = f.options.map((o) => [o.label, o.value, o.description]);
  const id = "field-" + f.key;
  index.push({
    id,
    title: `${f.name} · ${f.level} ${levels[f.level][0]} · ${f.group}`,
    text: [f.key, f.path, f.question, f.rule, ...entries.flat(), ...options.flat()].join(" "),
  });
  return `<section id="${id}" hidden><div class="kicker">${f.level} ${levels[f.level][0]}　/　${esc(f.group)}</div>
      <h3>${esc(f.name)}</h3>${f.question ? `<p class="question">${esc(f.question)}</p>` : ""}
      <p class="rule">${esc(f.rule)}</p>
      <dl>${entries.map(([label, value]) => `<div><dt>${label}</dt><dd>${label === "字段路径" ? `<code>${esc(value)}</code>` : esc(value)}</dd></div>`).join("")}</dl>
${options.length ? `      <h4>固定取值 · ${options.length} 项</h4><ul>${options.map(([name, code, description]) => `<li><b>${esc(name)}</b> <code>${esc(code)}</code><br>${esc(description)}</li>`).join("")}</ul>` : ""}
    </section>`;
}
const details = `<dialog id="feature-dialog" aria-labelledby="detail-heading">
  <div class="dialog-header"><h2 id="detail-heading">字段详情</h2><button type="button" class="close-button" data-close aria-label="关闭字段详情" autofocus>×</button></div>
  ${registry.map(detail).join("\n")}</dialog>`;
const examples = rows("提问及背景");
const notes = [
  ["口径待选", "支付 GMV 和确认收入都能解释“销售额”。要先确认用户采用哪一个。"],
  ["前文已确认", "仍有两种业务定义。前文已经选定支付 GMV，歧义变为“否”，可以沿用该约定。"],
  ["省略指标名", "“上个月”只改变时间。任务仍需确认收入，本轮没有再次点名指标。"],
  ["并列两指标", "用户希望分别得到两个结果。为两个目标各存一条检查记录，各自核对定义。"],
  ["用户给出算法", "“实收减履约费”给出了完整算法。可见目录里没有登记这个指标，口径仍然存在。"],
  ["只有名称", "可见目录里有名称。计算定义尚缺，需要先问清怎么算。"],
  ["要求互斥", "两项要求各自清楚，但同一个销售额无法同时只按两种事件确认，需要用户取舍。"],
  ["无需指标", "只搭看板布局，目标清单明确为空。逐指标的检查全部不适用。"],
];
assert.equal(examples.length, notes.length);
const labels = ["涉及指标", "本轮提到指标", "目录有指标", "口径存在", "口径歧义", "口径冲突"];
const cases = tabSet(
  "切换例题",
  examples.map(([text, ...answers], i) => {
    assert.equal(answers.length, labels.length);
    const [name, explain] = notes[i];
    const id = "example-" + (i + 1);
    const context = text.replace(/^同一句话，/, examples[0][0].split("？")[0] + "？");
    const [question, background] = context.split(/(?<=[？。])/, 2);
    index.push({ id, title: `例题 ${i + 1} · ${name}`, text: context + " " + explain });
    return {
      id,
      title: `<small>0${i + 1}</small> ${name}`,
      body: `<strong>${esc(question)}</strong>${background ? `<p class="background">${esc(background)}</p>` : ""}<dl>${answers.map((v, j) => `<div><dt>${labels[j]}</dt><dd class="${v.startsWith("是") ? "yes" : ""}">${esc(v)}</dd></div>`).join("")}</dl><p>${explain}</p>`,
    };
  }),
  "examples",
);
function matrixRow(name, fields) {
  return `<tr><td>${name}</td>${stats(fields)
    .map((n) => `<td>${n}</td>`)
    .join("")}</tr>`;
}
const matrix = `<div class="table-wrap matrix" tabindex="0" role="region" aria-label="第 36 课使用能力，按字段计数"><table>
<thead><tr><th>价值等级</th><th>字典条目</th><th>可筛选</th><th>可看分布</th><th>可补标</th></tr></thead>
<tbody>${tiers.map((l) => matrixRow(l + " " + levels[l][0], groups[l])).join("")}${matrixRow("合计", registry)}</tbody></table></div>`;
const coverage = `<form class="coverage">
  <div><strong>覆盖率试算</strong><p>示例数据，可修改数量。适用数 = 可回查样本数 − 不适用数，覆盖率 = 已知数 ÷ 适用数。</p></div>
  <button type="button" class="plain-button">重置示例</button>
  <div class="numbers">
    <label>可回查样本数<input name="total" type="number" min="0" value="12" required></label>
    <label>不适用数<input name="excluded" type="number" min="0" value="2" required></label>
    <label>已知数<input name="known" type="number" min="0" value="8" required></label>
    <output aria-live="polite"></output>
  </div></form>`;

const scratch = await mkdtemp(join(tmpdir(), "evalops-reader-"));
const staged = local(config.output + "." + process.pid + ".tmp");
try {
  const output = join(scratch, "review.html");
  await renderReview(fileURLToPath(local("edition.json")), { output });
  let html = await applyCourseReader(await readFile(output, "utf8"), config);
  const [css, js] = await Promise.all([read("features.css"), read("features.js")]);
  for (const [key, content] of Object.entries({ levels: chooser, cases, matrix, coverage })) {
    const slot = `<p>{{${key}}}</p>`;
    assert.ok(html.includes(slot), "缺少阅读版插槽 " + key);
    html = html.replace(slot, () => content);
  }
  // 让阅读器的章节、字段和题设共享同一检索入口。
  html = html.replace(
    /(<script type="application\/json" id="document-data">)(.*?)(<\/script>)/s,
    (_, start, data, end) => {
      const payload = JSON.parse(data);
      payload.search.forEach((row) => {
        row.text = row.text.replace(/{{\w+}}/g, "").trim();
      });
      payload.search.push(...index);
      return start + JSON.stringify(payload).replaceAll("<", "\\u003c") + end;
    },
  );
  html = html
    .replace('aria-label="设计表格"', 'aria-label="选型取舍"')
    .replace('class="table-wrap"', 'class="table-wrap decisions"')
    .replace(
      'class="search-trigger" type="button" data-search',
      'class="search-trigger" type="button" data-shortcut',
    )
    .replace("检索设计与代码", "检索章节、字段与例题")
    .replace("</head>", () => `<style id="feature-theme">${css}</style></head>`)
    .replace('<dialog id="search-dialog"', () => details + '\n<dialog id="search-dialog"')
    .replace("</body>", () => `<script>${js}</script></body>`);
  assert.ok(
    html.includes("field-difficulty") &&
      html.includes("example-8") &&
      html.includes("data-shortcut"),
  );
  await writeFile(staged, html, { flag: "wx" });
  await rename(staged, local(config.output));
  console.log(fileURLToPath(local(config.output)));
} finally {
  await rm(scratch, { recursive: true, force: true });
  await rm(staged, { force: true });
}
