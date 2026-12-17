import assert from "node:assert/strict";
import { test } from "node:test";
import { copyFile, mkdtemp, mkdir, readFile, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { prepareLessonResources } from "../scripts/lesson-resources.mjs";

const app = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const lessons = JSON.parse(await readFile(path.join(app, "src/lib/lesson-resources.json"), "utf8"));

test("course resources list lessons 7–37 in order", () => {
  assert.deepEqual(
    lessons.map((lesson) => lesson.number),
    Array.from({ length: 31 }, (_, index) => index + 7),
  );
});

test("lesson 10 preserves the interactive manual and its shared downloads", async (t) => {
  const lesson = lessons.find(({ number }) => number === 10);
  assert.deepEqual(
    lesson.artifacts.map(({ id }) => id),
    ["follow-along"],
  );
  const [manual] = lesson.artifacts;
  const root = await mkdtemp(path.join(tmpdir(), "compass-manual-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const fixture = path.join(root, "apps/home");
  await mkdir(path.join(fixture, "src/lib"), { recursive: true });
  await mkdir(path.join(fixture, "public/follow-along"), { recursive: true });
  await writeFile(path.join(fixture, "src/lib/lesson-resources.json"), JSON.stringify([lesson]));
  await copyFile(path.join(app, "public/follow-along/index.html"), path.join(root, manual.source));
  await prepareLessonResources(fixture, 10);
  const html = await readFile(path.join(fixture, "public", manual.href), "utf8");
  assert.match(html, /href="#setup"/);
  assert.doesNotMatch(html, /home-reader-overrides/);
  for (const target of ["lessons/index.html", "library/index.html", "compass-follow-along.zip"]) {
    assert.ok(html.includes(`href="../../../follow-along/${target}"`), target);
  }
});

test("lesson 33 supplies offline designs, prototype styling and both original diagrams", async () => {
  const lesson = lessons.find((item) => item.number === 33);
  assert.deepEqual(
    lesson.artifacts.map((item) => item.id),
    ["technical-design", "memory-taxonomy", "product-design", "ui-prototype", "sdd-retrospective"],
  );
  for (const item of lesson.artifacts) {
    const html = await readFile(path.resolve(app, "../..", item.source), "utf8");
    assert.doesNotMatch(html, /<script\b[^>]*\bsrc=|<link\b[^>]*\brel="stylesheet"/i);
    if (item.id === "ui-prototype") {
      assert.match(html, /id="btn-open-create"/);
      assert.match(html, /\.app-shell\s*\{/);
    } else if (item.id === "sdd-retrospective") {
      assert.match(html, /<svg\b/);
    } else {
      assert.match(html, /class="lesson-controls"/);
      assert.match(html, /class="diagram-stage"[^>]*>\s*<svg/);
    }
    if (item.id === "technical-design" || item.id === "memory-taxonomy") {
      const index = item.id === "technical-design" ? 0 : 1;
      const image = await readFile(path.resolve(app, "../..", lesson.assets[index].source));
      assert.ok(html.includes("data:image/png;base64," + image.toString("base64")));
    }
  }
});

test("lesson 35 opens the technical design first and includes a standalone MemoryOps prototype", async () => {
  const lesson = lessons.find((item) => item.number === 35);
  assert.deepEqual(
    lesson.artifacts.map((item) => item.id),
    ["technical-design", "ui-prototype", "sdd-retrospective"],
  );
  const [design, prototype] = lesson.artifacts;
  assert.equal(design.markdown.href, "/resources/lessons/35/technical-design.md");
  for (const item of [design, prototype]) {
    const html = await readFile(path.resolve(app, "../..", item.source), "utf8");
    assert.doesNotMatch(html, /<script\b[^>]*\bsrc=|<link\b[^>]*\brel="stylesheet"/i);
    if (item === design) {
      assert.match(html, /class="lesson-controls"/);
      assert.match(html, /class="diagram-stage"[^>]*>\s*<svg/);
      const diagram = lesson.assets.find((asset) =>
        asset.href.endsWith("/memoryops-architecture.svg"),
      );
      assert.equal(diagram.href, "/resources/lessons/35/memoryops-architecture.svg");
      const svg = await readFile(path.resolve(app, "../..", diagram.source), "utf8");
      const markdown = await readFile(path.resolve(app, "../..", design.markdown.source), "utf8");
      assert.ok(markdown.includes(`](${path.basename(diagram.href)})`));
      const data = html.match(
        /<script type="application\/json" id="document-data">([\s\S]*?)<\/script>/,
      );
      assert.ok(data, "The offline reader should include the diagram source");
      assert.equal(JSON.parse(data[1]).codes[0].trim(), svg.trim());
    } else {
      assert.match(html, /\.app-shell\s*\{/);
      assert.match(html, /data-pstate="purge-confirm"/);
    }
  }
});

async function publishEvalOpsLesson(t, lesson) {
  const root = await mkdtemp(path.join(tmpdir(), "compass-evalops-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const fixture = path.join(root, "apps/home");
  await mkdir(path.join(fixture, "src/lib"), { recursive: true });
  await writeFile(path.join(fixture, "src/lib/lesson-resources.json"), JSON.stringify([lesson]));
  const inputs = [...lesson.artifacts, ...(lesson.assets ?? [])];
  for (const source of inputs.flatMap((item) => [
    item.source,
    ...(item.markdown ? [item.markdown.source] : []),
    ...(item.inlineAssets ?? []),
  ])) {
    const target = path.join(root, source);
    await mkdir(path.dirname(target), { recursive: true });
    await copyFile(path.resolve(app, "../..", source), target);
  }
  await prepareLessonResources(fixture, lesson.number);
  const read = (item) => readFile(path.join(fixture, "public", item.href), "utf8");
  return { root, fixture, read };
}

test("lesson 36 distributes three offline EvalOps pages and preserves the prototype script order", async (t) => {
  const lesson = lessons.find((item) => item.number === 36);
  assert.deepEqual(
    lesson.artifacts.map((item) => item.id),
    ["technical-design", "features", "ui-prototype"],
  );
  const [design, features, prototype] = lesson.artifacts;
  const { root, fixture, read } = await publishEvalOpsLesson(t, lesson);
  for (const item of lesson.artifacts) {
    const html = await read(item);
    assert.doesNotMatch(html, /<script\b[^>]*\bsrc=|<link\b[^>]*\brel="stylesheet"/i);
    if (item === prototype) {
      assert.match(html, /src="data:image\/svg\+xml;base64,/);
      assert.match(html, /\.app-shell\s*\{/);
      const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((match) => match[1]);
      assert.equal(scripts.length, 4);
      for (const [index, name] of [
        "feature-fields.js",
        "field-catalog.js",
        "run-review.js",
        "evalops.js",
      ].entries()) {
        assert.equal(
          scripts[index],
          await readFile(path.join(root, path.dirname(prototype.source), name), "utf8"),
        );
      }
    } else {
      assert.match(html, /class="lesson-controls"/);
      assert.equal(
        await read(item.markdown),
        await readFile(path.join(root, item.markdown.source), "utf8"),
      );
    }
  }
  assert.match(await read(design), /data-factory="benchmark"/);
  assert.match(await read(features), /id="tab-P0"/);
  assert.match(await read(lesson.assets[0]), /<svg\b/);
  await rm(path.join(root, prototype.inlineAssets[0]));
  await assert.rejects(prepareLessonResources(fixture, 36), /Missing lesson resource/);
});

test("lesson 37 distributes the design, AI guide with prompts and offline gold review prototype", async (t) => {
  const lesson = lessons.find((item) => item.number === 37);
  assert.deepEqual(
    lesson.artifacts.map((item) => item.id),
    ["technical-design", "ai-dataset-guide", "ui-prototype"],
  );
  assert.equal(lesson.guide.id, "practice-guide");
  assert.equal(lesson.guide.href, "/follow-along/library/references-eval-datasets.html");
  const [design, guide, prototype] = lesson.artifacts;
  const { root, read } = await publishEvalOpsLesson(t, lesson);
  for (const item of lesson.artifacts) {
    const html = await read(item);
    assert.doesNotMatch(html, /<script\b[^>]*\bsrc=|<link\b[^>]*\brel="stylesheet"/i);
    if (item !== prototype) {
      assert.match(html, /class="lesson-controls"/);
      assert.equal(
        await read(item.markdown),
        await readFile(path.join(root, item.markdown.source), "utf8"),
      );
    }
  }
  assert.match(await read(design), /从经营问题到可复用的评测集/);
  const appendix = (await read(guide)).split("开发对话中的关键 Prompt 原文</h2>")[1];
  assert.equal(appendix.match(/class="code-block prompt"/g)?.length, 18);
  const demo = await read(prototype);
  assert.match(demo, /src="data:image\/svg\+xml;base64,/);
  assert.match(demo, /id="gold-sheet"/);
  assert.match(demo, /drawOfflineRing/);
  const scripts = [...demo.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((match) => match[1]);
  const inputs = prototype.inlineAssets.filter((name) => name.endsWith(".js"));
  assert.equal(scripts.length, inputs.length);
  for (const [i, name] of inputs.entries()) {
    assert.equal(scripts[i], await readFile(path.join(root, name), "utf8"));
  }
});

for (const lesson of lessons) {
  test(`lesson ${lesson.number} editions exist and are included in cache inputs`, async () => {
    const turbo = JSON.parse(await readFile(path.join(app, "turbo.json"), "utf8"));
    for (const artifact of lesson.artifacts) {
      const source = await readFile(path.resolve(app, "../..", artifact.source), "utf8");
      assert.match(source, /<!doctype html>/i);
      assert.match(
        artifact.href,
        new RegExp(`^/resources/lessons/${lesson.number}/[\\w-]+\\.html$`),
      );
      for (const task of ["build", "test"])
        assert.ok(turbo.tasks[task].inputs.includes(`$TURBO_ROOT$/${artifact.source}`));
      for (const source of artifact.inlineAssets ?? []) {
        for (const task of ["build", "test"])
          assert.ok(turbo.tasks[task].inputs.includes(`$TURBO_ROOT$/${source}`));
      }
      if (artifact.markdown) {
        const { source, href } = artifact.markdown;
        assert.match(await readFile(path.resolve(app, "../..", source), "utf8"), /^# /);
        assert.equal(href, artifact.href.replace(/\.html$/, ".md"));
        for (const task of ["build", "test"])
          assert.ok(turbo.tasks[task].inputs.includes(`$TURBO_ROOT$/${source}`));
      }
    }
    for (const asset of lesson.assets ?? []) {
      await readFile(path.resolve(app, "../..", asset.source));
      assert.match(asset.href, new RegExp(`^/resources/lessons/${lesson.number}/`));
      for (const task of ["build", "test"])
        assert.ok(turbo.tasks[task].inputs.includes(`$TURBO_ROOT$/${asset.source}`));
    }
  });
}

test("distribution preserves multiple artifacts per lesson and rejects missing sources", async () => {
  const fixture = await mkdtemp(path.join(tmpdir(), "compass-lessons-"));
  try {
    await mkdir(path.join(fixture, "src/lib"), { recursive: true });
    await mkdir(path.join(fixture, "reference/lessons/11"), { recursive: true });
    const artifacts = ["design", "appendix"].map((id) => ({
      id,
      source: `design/${id.toUpperCase()}.html`,
      href: `/resources/lessons/11/${id}.html`,
    }));
    artifacts[0].markdown = { source: "design/DESIGN.md", href: "/resources/lessons/11/design.md" };
    const markdown = "# Design\n\n[Appendix](APPENDIX.html#details)\n";
    const markdownSource = path.join(fixture, "reference/lessons/11/design.md");
    const markdownDestination = path.join(fixture, "public/resources/lessons/11/design.md");
    await writeFile(
      path.join(fixture, "src/lib/lesson-resources.json"),
      JSON.stringify([{ number: 11, artifacts }]),
    );
    for (const artifact of artifacts)
      await writeFile(
        path.join(fixture, "reference/lessons/11", `${artifact.id}.html`),
        `<html><head></head>${artifact.id}<a href="APPENDIX.html#details">Appendix</a></html>`,
      );
    await writeFile(markdownSource, markdown);
    await prepareLessonResources(fixture);
    for (const artifact of artifacts)
      assert.match(
        await readFile(path.join(fixture, "public", artifact.href), "utf8"),
        /href="appendix\.html#details"/,
      );
    assert.equal(await readFile(markdownDestination, "utf8"), markdown);
    await rm(markdownSource);
    await assert.rejects(prepareLessonResources(fixture), /Missing lesson resource: .*design\.md/);
    assert.match(
      await readFile(path.join(fixture, "public/resources/lessons/11/design.html"), "utf8"),
      /home-reader-overrides/,
    );
  } finally {
    await rm(fixture, { recursive: true, force: true });
  }
});

test("single lesson publication preserves other lessons and distributes linked editions", async () => {
  const fixture = await mkdtemp(path.join(tmpdir(), "compass-lesson-publish-"));
  try {
    const source = path.join(fixture, "reference/lessons/23");
    const previous = path.join(fixture, "public/resources/lessons/22");
    const current = path.join(fixture, "public/resources/lessons/23");
    await mkdir(source, { recursive: true });
    await mkdir(previous, { recursive: true });
    await mkdir(current, { recursive: true });
    await writeFile(path.join(current, "retired.html"), "retired edition");
    await writeFile(path.join(current, "retired.md"), "# Retired edition");
    await mkdir(path.join(fixture, "src/lib"), { recursive: true });
    await writeFile(path.join(previous, "technical-design.html"), "previous edition");
    const lesson = (number) => ({
      number,
      artifacts: [
        { source: "TECH_DESIGN.html", href: `/resources/lessons/${number}/technical-design.html` },
        { source: "VECTOR_SEARCH.html", href: `/resources/lessons/${number}/vector-search.html` },
      ],
    });
    await writeFile(
      path.join(fixture, "src/lib/lesson-resources.json"),
      JSON.stringify([lesson(22), lesson(23)]),
    );
    await writeFile(
      path.join(source, "technical-design.html"),
      '<html><head></head><a href="VECTOR_SEARCH.html#section-2">专题</a><a href="RETIRED.html">旧专题</a></html>',
    );
    await writeFile(path.join(source, "vector-search.html"), "<html><head></head></html>");
    await prepareLessonResources(fixture, 23);
    assert.equal(
      await readFile(path.join(previous, "technical-design.html"), "utf8"),
      "previous edition",
    );
    const published = await readFile(
      path.join(fixture, "public/resources/lessons/23/technical-design.html"),
      "utf8",
    );
    assert.match(published, /href="vector-search\.html#section-2"/);
    assert.match(published, /旧专题/);
    assert.doesNotMatch(published, /href="RETIRED\.html"/);
    await assert.rejects(readFile(path.join(current, "retired.html")), { code: "ENOENT" });
    await assert.rejects(readFile(path.join(current, "retired.md")), { code: "ENOENT" });
    await assert.rejects(prepareLessonResources(fixture, 99), /Unknown lesson/);
  } finally {
    await rm(fixture, { recursive: true, force: true });
  }
});

test("nested lesson folders rewrite colliding basenames, strip unpublished md links, and copy static assets", async () => {
  const root = await mkdtemp(path.join(tmpdir(), "compass-lesson-nested-"));
  const fixture = path.join(root, "apps/home");
  try {
    await mkdir(path.join(fixture, "src/lib"), { recursive: true });
    await mkdir(path.join(root, "docs/lesson-07/sdd"), { recursive: true });
    await mkdir(path.join(root, "docs/lesson-07/ce"), { recursive: true });
    await mkdir(path.join(root, "docs/lesson-07/visuals"), { recursive: true });
    await writeFile(
      path.join(fixture, "src/lib/lesson-resources.json"),
      JSON.stringify([
        {
          number: 7,
          artifacts: [
            {
              id: "overview",
              source: "docs/lesson-07/index.html",
              href: "/resources/lessons/7/overview.html",
            },
            {
              id: "sdd",
              source: "docs/lesson-07/sdd/method.html",
              href: "/resources/lessons/7/sdd.html",
            },
            {
              id: "ce",
              source: "docs/lesson-07/ce/method.html",
              href: "/resources/lessons/7/ce.html",
            },
          ],
          assets: [
            {
              source: "docs/lesson-07/visuals/cover.png",
              href: "/resources/lessons/7/visuals/cover.png",
            },
          ],
        },
      ]),
    );
    await writeFile(
      path.join(root, "docs/lesson-07/index.html"),
      '<!doctype html><html><head></head><a href="sdd/method.html">SDD</a><a href="ce/method.html">CE</a><a href="README.md">说明</a></html>',
    );
    await writeFile(
      path.join(root, "docs/lesson-07/sdd/method.html"),
      '<!doctype html><html><head></head><a href="../index.html">首页</a><a href="../ce/method.html#l2">CE</a><a href="method.md">原文</a></html>',
    );
    await writeFile(
      path.join(root, "docs/lesson-07/ce/method.html"),
      '<!doctype html><html><head></head><a href="../sdd/method.html">SDD</a></html>',
    );
    await writeFile(path.join(root, "docs/lesson-07/visuals/cover.png"), "png-bytes");

    await prepareLessonResources(fixture, 7);

    const overview = await readFile(
      path.join(fixture, "public/resources/lessons/7/overview.html"),
      "utf8",
    );
    assert.match(overview, /href="sdd\.html"/);
    assert.match(overview, /href="ce\.html"/);
    assert.doesNotMatch(overview, /href="README\.md"/);
    assert.match(overview, /说明/);

    const sdd = await readFile(path.join(fixture, "public/resources/lessons/7/sdd.html"), "utf8");
    assert.match(sdd, /href="overview\.html"/);
    assert.match(sdd, /href="ce\.html#l2"/);
    assert.doesNotMatch(sdd, /href="method\.md"/);
    assert.match(sdd, /原文/);

    assert.equal(
      await readFile(path.join(fixture, "public/resources/lessons/7/visuals/cover.png"), "utf8"),
      "png-bytes",
    );
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});
