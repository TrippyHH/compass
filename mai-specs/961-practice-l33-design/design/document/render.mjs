import { mkdtemp, readFile, rename, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { renderCourseEdition } from "../../../../scripts/course-design/reader.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const feature = path.resolve(here, "../..");
const requireRenderer = createRequire(
  new URL("../../../../.agents/skills/my-design-to-html/package.json", import.meta.url),
);
const { chromium } = requireRenderer("playwright");
const documents = [
  {
    id: "technical-design",
    title: "分层记忆抽取与存储架构",
    subtitle: "沿显式写入和对话后的异步抽取，查看个人记忆如何入库、更新版本与撤销。",
    source: "design/TECH_DESIGN.html",
    cover: ["compass-memory-four-stages.png", "个人记忆的内容、来源、抽取以及存储与使用总览"],
  },
  {
    id: "memory-taxonomy",
    title: "分层记忆体系与抽取规范",
    subtitle: "短期提问、中期事项与长期偏好各自如何保存，哪些来源可以触发抽取。",
    source: "spec/MEMORY_TAXONOMY.md",
    cover: [
      "compass-memory-four-stages-detailed.png",
      "个人记忆从内容选择、上下文取数到抽取与版本写入的实现详图",
    ],
  },
  {
    id: "product-design",
    title: "个人记忆写入与管理 · 产品设计",
    subtitle: "从用户交代偏好到后台归档，查看业务规则、个人记忆页面和四组验收场景。",
    source: "spec/PRD.md",
  },
];

// The existing review HTML owns the figures, tables, prompt examples and code tabs.
// Read its DOM without executing its online scripts, then use the project's offline reader.
async function technicalGuide(html) {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    return await page.evaluate((source) => {
      const doc = new DOMParser().parseFromString(source, "text/html");
      const section = doc.querySelector(".sections-flow");
      if (!section) throw new Error("技术方案缺少正文章节");
      const fence = (language, value) =>
        "\n\n```" + language + "\n" + value.trimEnd() + "\n```\n\n";
      function markdown(node) {
        if (node.nodeType === Node.TEXT_NODE) return node.textContent.replace(/\s+/g, " ");
        if (node.nodeType !== Node.ELEMENT_NODE) return "";
        const children = () => Array.from(node.childNodes, markdown).join("").trim();
        switch (node.tagName) {
          case "H2":
          case "H3":
            return "\n\n" + "#".repeat(Number(node.tagName[1])) + " " + children() + "\n\n";
          case "P":
            return "\n\n" + children() + "\n\n";
          case "UL":
            return (
              "\n\n" + Array.from(node.children, (li) => "- " + markdown(li)).join("\n") + "\n\n"
            );
          case "STRONG":
            return "**" + children() + "**";
          case "CODE":
            return "`" + node.textContent + "`";
          case "TABLE": {
            const rows = Array.from(node.rows, (row) =>
              Array.from(row.cells, (cell) => markdown(cell).replaceAll("|", "\\|")),
            );
            rows.splice(
              1,
              0,
              rows[0].map(() => "---"),
            );
            return "\n\n" + rows.map((row) => "| " + row.join(" | ") + " |").join("\n") + "\n\n";
          }
          case "FIGURE":
            return fence(
              "mermaid " + node.querySelector("figcaption").textContent,
              '%%{init: {"handDrawnSeed": 33}}%%\n' +
                node.querySelector("[data-mermaid]").textContent,
            );
          case "PRE": {
            const code = node.querySelector("code");
            const language = code.className.replace("language-", "");
            const label = node.closest("[data-tab]")?.getAttribute("data-tab") ?? "";
            return fence((language + " " + label).trim(), code.textContent);
          }
          case "BR":
            return " ";
          default:
            if (node.classList.contains("code-head")) {
              return "\n\n" + Array.from(node.children, markdown).join("  \n") + "\n\n";
            }
            return Array.from(node.childNodes, markdown).join("");
        }
      }
      const overview = doc.querySelector(".hero-graphic svg").cloneNode(true);
      overview.setAttribute("xmlns", "http://www.w3.org/2000/svg");
      const colors = { brand: "#265b4a", text: "#172c25", muted: "#52655c", border: "#879a90" };
      const svg = overview.outerHTML.replace(
        /var\(--doc-(brand|text|muted|border)\)/g,
        (_, token) => colors[token],
      );
      return (
        "## 双轨写入与版本管理\n\n" + fence("diagram-svg 双轨写入与存储", svg) + markdown(section)
      );
    }, html);
  } finally {
    await browser.close();
  }
}

const directory = await mkdtemp(path.join(here, ".home-edition-"));
try {
  const classroom = await readFile(path.join(here, "classroom.md"), "utf8");
  const destinations = new Map([
    ["MEMORY_TAXONOMY.md", "memory-taxonomy.html"],
    ["prototype/index.html", "ui-prototype.html"],
    ...[...documents.map((edition) => edition.id), "ui-prototype"].map((id) => [
      id + ".html",
      id + ".html",
    ]),
  ]);
  const taxonomy = await readFile(path.join(feature, "spec/MEMORY_TAXONOMY.md"), "utf8");
  const topics = [...taxonomy.matchAll(/^#{2,6} (.+)$/gm)];
  for (const [index, topic] of topics.entries()) {
    const slug = topic[1]
      .toLowerCase()
      .replace(/[^\p{L}\p{N}_ -]/gu, "")
      .trim()
      .replace(/ +/g, "-");
    destinations.set("MEMORY_TAXONOMY.md#" + slug, "memory-taxonomy.html#section-" + index);
  }
  for (const edition of documents) {
    const source = path.join(feature, edition.source);
    const raw = await readFile(source, "utf8");
    // A chapter title already appears in the reading header.
    let guide =
      edition.id === "technical-design"
        ? (await technicalGuide(raw)) + "\n" + classroom
        : raw.replace(/^# [^\n]+\n+/, "");
    const links = new Map();
    guide = guide.replace(
      /\[([^\]\n]+)\]\(([\w./-]+\.(?:md|html)(?:#[^\s)]*)?)\)/gu,
      (_, text, target) => {
        const destination = destinations.get(target);
        if (!destination) return text;
        const anchor = "related-doc-" + links.size;
        links.set(anchor, destination);
        return "[" + text + "](#" + anchor + ")";
      },
    );
    const staged = path.join(directory, edition.id + ".html");
    const conf = {
      lesson: 33,
      title: edition.title,
      subtitle: edition.subtitle,
      brand: "Compass",
      source,
      guide: "guide.md",
      output: staged,
      ...(edition.cover && {
        cover: { file: path.join(feature, "design", edition.cover[0]), alt: edition.cover[1] },
      }),
    };
    await writeFile(path.join(directory, "guide.md"), guide);
    const config = path.join(directory, "edition.json");
    await writeFile(config, JSON.stringify(conf));
    await renderCourseEdition(config);
    let html = await readFile(staged, "utf8");
    for (const [anchor, href] of links)
      html = html.replaceAll('href="#' + anchor + '"', 'data-related-document href="' + href + '"');
    // Home suggests a lesson-prefixed filename for each download. Sibling links
    // also work when the reader saves the four files together using those names.
    if (links.size) {
      html = html.replace(
        "</body>",
        `<script>
        if (location.protocol === "file:" && location.pathname.split("/").pop().startsWith("Compass-L33-")) {
          for (const link of document.querySelectorAll("a[data-related-document]"))
            link.setAttribute("href", "Compass-L33-" + link.getAttribute("href"));
        }
      </script></body>`,
      );
    }
    await writeFile(staged, html);
  }
  const prototype = await readFile(path.join(feature, "spec/prototype/index.html"), "utf8");
  const sharedStyle = '<link rel="stylesheet" href="../../../_ui/base.css" />';
  if (!prototype.includes(sharedStyle)) throw new Error("请核对原型的共享样式入口");
  const css = await readFile(path.resolve(feature, "../_ui/base.css"), "utf8");
  await writeFile(
    path.join(directory, "ui-prototype.html"),
    prototype.replace(sharedStyle, () => "<style>\n" + css + "\n</style>"),
  );
  for (const id of [...documents.map((d) => d.id), "ui-prototype"]) {
    await rename(path.join(directory, id + ".html"), path.join(here, id + ".html"));
  }
} finally {
  await rm(directory, { recursive: true, force: true });
}
