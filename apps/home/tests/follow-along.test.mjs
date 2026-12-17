import assert from "node:assert/strict";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { unzipSync } from "fflate";
import { prepareFollowAlong } from "../scripts/follow-along.mjs";

test("follow-along downloads and manual links work outside lesson resources", async (t) => {
  const dir = await mkdtemp(path.join(tmpdir(), "follow-along-"));
  t.after(() => rm(dir, { recursive: true, force: true }));
  await prepareFollowAlong(dir);
  const html = await readFile(
    new URL("../public/follow-along/index.html", import.meta.url),
    "utf8",
  );
  assert.doesNotMatch(html, /直播演示|LIVE 04|(?:id|href)=["']#?live["']|\bshowSlide\(/);
  const oldExample = /第\s*24\s*课|compass-l24\b|course-context\/L24\/|lesson-24-checkpoint-/;
  assert.doesNotMatch(html, oldExample);
  assert.doesNotMatch(html, /模型停用|已停用的模型|data-combo=|data-progress=|data-pick=/);
  const sections = [...html.matchAll(/<(?:header|section) id="([^"]+)"/g)].map((match) => match[1]);
  assert.deepEqual(sections, ["overview", "paths", "skills", "setup"]);
  assert.match(html.replace(/\s+/g, " "), /从第 11 课开始[^<]*电商经营分析 Agent/);
  const choices = [...html.matchAll(/<dt><b>([ABXY])<\/b>/g)].map((match) => match[1]);
  assert.deepEqual(choices, ["A", "B", "X", "Y"]);
  const setup = html.match(/<section id="setup"[^>]*>([\s\S]*?)<\/section>/);
  assert.ok(setup);
  assert.match(setup[1], /href="compass-follow-along.zip"\s+download/);
  assert.equal(html.match(/href=["']compass-follow-along\.zip["']/g)?.length, 1);
  assert.match(setup[1], /compass-practice/);
  assert.doesNotMatch(html, /install\.py|Compass练习/);
  assert.match(setup[1], /<code>@<\/code>.*compass-prepare/s);
  assert.doesNotMatch(html, /[" >]\/skills[" <]/);
  for (const [, file] of html.matchAll(/href="([^"#]+\.(?:md|zip))"/g)) {
    assert.ok((await readFile(path.join(dir, file))).length, file);
  }
  const files = unzipSync(await readFile(path.join(dir, "compass-follow-along.zip")));
  const names = Object.keys(files);
  assert.ok(!names.some((name) => name.includes("/evals/")));
  assert.ok(
    names.includes("compass-practice/.agents/skills/compass-prepare/references/lessons.json"),
  );
  for (const name of names.filter((n) => n.endsWith("/SKILL.md"))) {
    const skill = Buffer.from(files[name]).toString("utf8");
    assert.doesNotMatch(skill, /\$compass-/);
    assert.doesNotMatch(skill, /[$@]compass-[a-z-]+\s+第\s*24\s*课/);
  }
  assert.equal(names.filter((n) => n.endsWith("/SKILL.md")).length, 4);
  assert.equal(names.filter((n) => /\/prompts\/\d.*\.md$/.test(n)).length, 17);
  const readme = Buffer.from(files["compass-practice/README.md"]).toString("utf8");
  assert.match(readme, /@compass-prepare/);
  assert.doesNotMatch(readme, oldExample);
  const skills = names
    .filter((name) => name.endsWith("/SKILL.md"))
    .map((name) => name.split("/").at(-2));
  const manualSkills = [...html.matchAll(/<h3><code>@([\w-]+)<\/code><\/h3>/g)].map(
    (match) => match[1],
  );
  assert.deepEqual(manualSkills.sort(), skills.sort());
  const examples = [...html.matchAll(/<div class="example">\s*<code[^>]*>@([\w-]+) ([^<]+)/g)];
  assert.deepEqual([...new Set(examples.map((m) => m[1]))].sort(), skills);
  assert.match(html, /<figure id="flow">/);
  assert.match(html, /<dialog id="mapZoom"/);
  for (const folder of [
    ".agents",
    "skills",
    "prompts",
    "compass-ref",
    "compass-mine",
    "compass-l11",
  ]) {
    assert.ok(setup[1].includes(folder + "/"), folder);
  }
  const prompt = html.match(/<code id="prompt">([^<]+)<\/code\s*>/)?.[1];
  assert.ok(prompt && readme.includes(prompt));
  for (const combo of ["AX", "AY", "BX", "BY"]) {
    const row = readme.split("\n").find((line) => line.startsWith("| " + combo));
    assert.ok(
      row?.includes(
        combo[0] === "A"
          ? "@compass-prepare 从第 11 课开始连续跟课"
          : "@compass-prepare 选练第 11 课",
      ),
    );
    assert.ok(
      row.includes(
        combo[1] === "X" ? "@compass-from-prd 第 11 课" : "@compass-from-design 第 11 课",
      ),
    );
  }
  assert.ok(!readme.includes("`/skills`"));
  for (const [, link] of readme.matchAll(/\]\(([^)]+)\)/g)) {
    assert.ok(files["compass-practice/" + link], link);
  }
  for (const name of names) {
    if (name === "compass-practice/README.md") continue;
    assert.match(name, /^compass-practice\/\.agents\/(skills|prompts)\//);
    if (name.endsWith("/references/lessons.json")) {
      assert.deepEqual(
        Buffer.from(files[name]),
        await readFile(new URL("../../../docs/guides/lessons/lessons.json", import.meta.url)),
      );
      continue;
    }
    const source = path.resolve(
      import.meta.dirname,
      "../../../docs/guides/follow-along/assets",
      name.slice("compass-practice/.agents/".length),
    );
    assert.deepEqual(Buffer.from(files[name]), await readFile(source));
  }
});

test("chapter catalog, individual readers and checked-in guides agree", async (t) => {
  const dir = await mkdtemp(path.join(tmpdir(), "compass-guides-"));
  t.after(() => rm(dir, { recursive: true, force: true }));
  await prepareFollowAlong(dir);
  const source = path.resolve(import.meta.dirname, "../../../docs/guides");
  const rows = JSON.parse(await readFile(path.join(source, "lessons/lessons.json"), "utf8"));
  assert.deepEqual(
    rows.map((x) => x.number),
    Array.from({ length: 27 }, (_, i) => 11 + i),
  );
  for (const [i, row] of rows.entries()) {
    assert.ok(row.completedTag, "缺少完成标签 " + row.number);
    assert.equal(row.baseTag, i ? rows[i - 1].completedTag : "v0.0.1");
  }
  const resources = JSON.parse(
    await readFile(new URL("../src/lib/lesson-resources.json", import.meta.url), "utf8"),
  );
  const index = await readFile(path.join(dir, "lessons/index.html"), "utf8");
  const main = await readFile(
    path.resolve(import.meta.dirname, "../public/follow-along/index.html"),
    "utf8",
  );
  assert.match(main, /href="lessons\/index.html"/);
  for (const [, link] of main.matchAll(/href="([^"#]+\.html)"/g))
    assert.ok((await readFile(path.join(dir, link))).length);
  const banners = new Set();
  for (const { number: n, title, baseTag, completedTag } of rows) {
    const file = "lessons/lesson-" + n;
    assert.ok(index.includes('href="lesson-' + n + '.html"'));
    const page = await readFile(path.join(dir, file + ".html"), "utf8");
    const md = await readFile(path.join(source, file + ".md"), "utf8");
    const resource = resources.find((lesson) => lesson.number === n);
    let download = md
      .replace("../follow-along/README.md", "../compass-follow-along.zip")
      .replace("../references/integration.md", "../library/references-integration.html");
    if (resource?.guide) {
      const { guide } = resource;
      const sourceLink = path.posix.relative("docs/guides/lessons", guide.source);
      const targetLink = path.posix.relative("/follow-along/lessons", guide.href);
      assert.ok(md.split("## 04")[1].includes(`](${sourceLink})`));
      download = download.replace(sourceLink, targetLink);
      assert.ok(page.includes(`href="${targetLink}"`));
      const topic = await readFile(path.join(dir, "lessons", targetLink), "utf8");
      if (n === 36) assert.match(topic, /重复入库并刷新列表/);
      if (n === 37) assert.match(topic, /评测集构建与复验/);
    }
    assert.equal(await readFile(path.join(dir, file + ".md"), "utf8"), download);
    assert.match(page, /<h2>本课目标概述<\/h2>/);
    const banner = page.match(/<svg class="banner"[\s\S]*?(?=<div class="layout">)/)?.[0];
    assert.ok(banner?.includes('height="100"'));
    assert.doesNotMatch(banner, /<text|<image/);
    assert.ok(!banners.has(banner));
    banners.add(banner);
    const prototypes = resource?.artifacts.filter((a) => a.id.endsWith("-prototype")) ?? [];
    assert.equal(page.includes("<iframe "), prototypes.length > 0);
    assert.equal(page.includes('aria-label="选择产品原型"'), prototypes.length > 1);
    for (const item of prototypes) assert.ok(page.includes("../.." + item.href));
    assert.doesNotMatch(page, /<(?:header|details|summary)\b/);
    assert.equal((page.match(/<blockquote>/g) || []).length, (md.match(/^> \*\*/gm) || []).length);
    assert.equal(
      (page.match(/<pre><code class="language-text">/g) || []).length,
      (md.match(/^(?:> )?```text$/gm) || []).length,
    );
    for (const [, href] of page.matchAll(/<a [^>]*href="([^"]+)"/g)) {
      if (href.startsWith("#")) assert.ok(page.includes('id="' + href.slice(1) + '"'), href);
      else if (href !== "../index.html" && !href.includes(":"))
        assert.ok((await readFile(path.resolve(dir, "lessons", href))).length, href);
    }
    assert.ok(page.includes('href="index.html">返回逐课目录</a>'));
    assert.ok(page.includes(title) && page.includes("本课目标概述"));
    assert.equal((page.match(/<section id="s\d"/g) || []).length, 6);
    assert.equal(page.includes('data-route="B"'), !!baseTag);
    assert.equal(page.includes('value="B" disabled'), !baseTag);
    assert.equal(md.includes("@compass-prepare 选练第 " + n + " 课"), !!baseTag);
    for (const content of [md, page]) {
      assert.ok(content.includes(baseTag));
      assert.ok(content.includes(completedTag));
    }
    assert.ok(!md.split("## 03")[0].includes(completedTag));
    assert.ok(md.includes("准备记录.md") && md.includes("branch: 当前分支名"));
    assert.equal((md.match(/^> branch: 当前分支名$/gm) || []).length, 2);
    if (n === 13) assert.equal((md.match(/REQUIREMENTS\.md/g) || []).length, 2);
    if (n === 11) assert.ok(md.includes("TECH_DESIGN.v2.md"));
    assert.ok(md.includes("02A 和 02B 只建档"));
    assert.ok(md.split("## 04")[1].includes("04A"));
    assert.ok(md.includes("my/L" + n + "-done"));
    assert.doesNotMatch(md, /<\/?(?:details|summary)>|{{|git add -A|upstream\//);
    assert.doesNotMatch(page, /{{\w+}}/);
  }
  const manual = "AI跟课手册（纯Prompt版）.md";
  const prompts = await readFile(path.join(dir, manual), "utf8");
  assert.equal(prompts, await readFile(path.join(source, "follow-along", manual), "utf8"));
  assert.equal((prompts.match(/^## \d/gm) || []).length, 17);
  const library = (file) => readFile(path.join(dir, "library", file), "utf8");
  const hub = await library("index.html");
  assert.equal(hub.match(/<section>/g)?.length, 4);
  const links = [...hub.matchAll(/<li><a href="([^"]+)">/g)].map(([, href]) => href);
  assert.equal(new Set(links).size, 10);
  const supplements = resources.filter((item) => item.guide);
  assert.deepEqual(
    supplements.map((item) => item.number),
    [14, 35, 36, 37],
  );
  const extras = supplements.map(({ guide }) => path.basename(guide.href));
  for (const extra of extras) assert.ok(!links.includes(extra));
  for (const file of [...links, ...extras]) {
    const body = await library(file);
    assert.doesNotMatch(body, /<a [^>]*href="(?!https?:)[^"]*\.md(?:#|")/);
    for (const [, to] of body.matchAll(/href="([^"]+)"/g)) {
      if (to.startsWith("#")) assert.ok(body.includes('id="' + to.slice(1) + '"'), to);
      else if (!to.includes(":") && to !== "../index.html")
        assert.ok((await library(to)).length, to);
    }
  }
  const reader = await library("follow-along-" + manual.replace(".md", ".html"));
  assert.equal(reader.match(/<pre><code class="language-text">/g)?.length, 17);
  assert.equal(reader.match(/href="#[0-9]+[a-z]?"/g)?.length, 17);
  assert.ok(reader.includes("先不读取老师的实现") && reader.includes("未登记 baseTag"));
  assert.match(
    await readFile(path.join(dir, "library/setup-README.html"), "utf8"),
    /href="setup-software\.html"/,
  );
  assert.match(
    await readFile(path.join(dir, "library/setup-software.html"), "utf8"),
    /compass-bootstrap/,
  );
});
