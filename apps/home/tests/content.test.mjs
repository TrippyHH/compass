import assert from "node:assert/strict";
import { test } from "node:test";
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { assignments } from "../src/lib/assignments.ts";
import { navigation, analysisCases } from "../src/lib/content.ts";

const app = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
test("follow-along is next to learning and every navigation destination exists", () => {
  assert.deepEqual(navigation.at(-1), { href: "/assignments", label: "课程作业" });
  const learning = navigation.findIndex((page) => page.href === "/learning");
  assert.ok(learning >= 0);
  assert.deepEqual(navigation[learning + 1], {
    href: "/practice",
    label: "跟随开发",
  });
  for (const page of navigation) {
    const file = path.join(app, "src/app", page.href, "page.tsx");
    assert.ok(existsSync(file), page.href);
  }
});

test("assignment entries match the repository directory and point to original briefs", () => {
  const catalog = readFileSync(path.resolve(app, "../../docs/assignments/README.md"), "utf8");
  const readme = readFileSync(path.resolve(app, "../../README.md"), "utf8");
  assert.ok(readme.includes("](docs/assignments/README.md)"));
  assert.equal(new Set(assignments.map((a) => a.slug)).size, assignments.length);
  for (const { chapter, lessons, title, slug, baseline, submit } of assignments) {
    const href = slug + "/README.md";
    const row = catalog.split("\n").find((line) => line.startsWith("| " + chapter));
    assert.ok(row?.includes("[" + title + "](" + href + ")"), chapter);
    for (const value of [lessons, baseline, submit]) assert.ok(row.includes(value), value);
    const dir = path.resolve(app, "../../docs/assignments", slug);
    const body = readFileSync(path.join(dir, "README.md"), "utf8");
    const manifest = readFileSync(path.join(dir, "manifest.yml"), "utf8");
    assert.ok(body.startsWith("# " + chapter + "作业：" + title));
    assert.ok(body.includes("作业提交方式"));
    assert.ok(manifest.includes("assignment: docs/assignments/" + href));
    if (baseline.startsWith("lesson-")) {
      assert.ok(body.includes(baseline) && manifest.includes(baseline));
    }
  }
});

test("twelve prototype scenario deep links exist", () => {
  const prototype = path.resolve(
    app,
    "../../mai-specs/999-compass-product-course-landing-app/design/prototype/scenarios.js",
  );
  const distributed = path.join(app, "reference/design/prototype/scenarios.js");
  const source = readFileSync(existsSync(distributed) ? distributed : prototype, "utf8");
  for (const [n] of analysisCases)
    assert.ok(source.includes(`S${n}`), `Missing prototype case S${n}`);
});
