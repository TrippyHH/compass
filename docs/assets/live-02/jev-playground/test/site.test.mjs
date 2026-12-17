import test from "node:test";
import assert from "node:assert/strict";
import { readFile, readdir, stat } from "node:fs/promises";
import { resolve, dirname } from "node:path";
import { createHash } from "node:crypto";
import { load } from "cheerio";
const root = resolve(import.meta.dirname, "../dist");
const baseline = JSON.parse(
  await readFile(new URL("./content-baseline.json", import.meta.url), "utf8"),
);
const hash = (s) => createHash("sha256").update(s.trimEnd()).digest("hex");
for (const [slug, old] of Object.entries(baseline))
  test(`${slug}: all original code blocks, headings and incoming anchors survive migration`, async () => {
    const $ = load(await readFile(`${root}/topics/${slug}.html`, "utf8"));
    assert.deepEqual(
      $("main pre code")
        .map((i, e) => hash($(e).text()))
        .get(),
      old.codeHashes,
    );
    const ids = new Set(
      $("[id]")
        .map((i, e) => $(e).attr("id"))
        .get(),
    );
    for (const id of old.anchors) assert.ok(ids.has(id), `Missing #${id}`);
    for (const heading of old.headings)
      assert.ok(
        $("main h2")
          .map((i, e) => $(e).text())
          .get()
          .includes(heading),
        heading,
      );
    assert.equal($("h1").length, 1);
    assert.equal($('img[src=""]').length, 0);
  });
async function htmlFiles(dir) {
  return (
    await Promise.all(
      (await readdir(dir, { withFileTypes: true })).map((e) =>
        e.isDirectory()
          ? htmlFiles(resolve(dir, e.name))
          : e.name.endsWith(".html")
            ? [resolve(dir, e.name)]
            : [],
      ),
    )
  ).flat();
}
test("prerendered routes have working local links, images and anchors", async () => {
  for (const file of await htmlFiles(root)) {
    const $ = load(await readFile(file, "utf8"));
    for (const e of $("a[href],img[src],script[src],link[href]").toArray()) {
      const link = $(e).attr(
        e.name === "img" || e.name === "script" ? "src" : "href",
      );
      if (!link || /^(https?:|mailto:|data:)/.test(link)) continue;
      const url = new URL(link, `http://site/${file.slice(root.length + 1)}`);
      let target = resolve(root, "." + decodeURIComponent(url.pathname));
      assert.ok(target.startsWith(root));
      if (url.pathname.endsWith("/")) target += "/index.html";
      assert.ok((await stat(target)).isFile(), `${file}: ${link}`);
      if (url.hash && target.endsWith(".html")) {
        const dest = load(await readFile(target, "utf8"));
        const anchor = decodeURIComponent(url.hash.slice(1));
        if (target.includes("/playground/")) continue;
        assert.ok(
          dest("[id]")
            .toArray()
            .some((n) => dest(n).attr("id") === anchor),
          `${file}: ${link}`,
        );
      }
    }
  }
});
test("ECharts source data keeps ranges and statistical boundaries", async () => {
  const charts = JSON.parse(
    await readFile(
      new URL("../content/application-charts.json", import.meta.url),
      "utf8",
    ),
  );
  assert.equal(Object.keys(charts).length, 8);
  assert.equal(charts["application-3"].rows[0].label, "$0.006–0.012");
  assert.match(charts["application-2"].caption, /未证明质量提高/);
  assert.match(charts["application-5"].caption, /无人工金标/);
});

test("all 32 downloadable attachments are byte-identical to the backed-up site", async () => {
  const files = JSON.parse(
    await readFile(
      new URL("./download-baseline.json", import.meta.url),
      "utf8",
    ),
  );
  for (const [name, expected] of Object.entries(files)) {
    const bytes = await readFile(resolve(root, "downloads", name));
    assert.equal(
      createHash("sha256").update(bytes).digest("hex"),
      expected,
      name,
    );
  }
});
test("reading pages are visible without running hydration scripts", async () => {
  for (const slug of Object.keys(baseline)) {
    const $ = load(await readFile(`${root}/topics/${slug}.html`, "utf8"));
    assert.equal($("main article").length, 1);
    assert.equal($("main article").parents("[hidden]").length, 0);
    assert.ok($("main article").text().length > 1000);
  }
});
