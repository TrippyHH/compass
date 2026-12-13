import assert from "node:assert/strict";
import { test } from "node:test";
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { navigation, analysisCases } from "../src/lib/content.ts";

const app = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
test("follow-along is next to learning and every navigation destination exists", () => {
  assert.equal(navigation.length, 8);
  const learning = navigation.findIndex((page) => page.href === "/learning");
  assert.ok(learning >= 0);
  assert.deepEqual(navigation[learning + 1], {
    href: "/follow-along/index.html",
    label: "跟随开发",
  });
  for (const page of navigation) {
    const file = page.href.endsWith(".html")
      ? path.join(app, "public", page.href)
      : path.join(app, "src/app", page.href, "page.tsx");
    assert.ok(existsSync(file), page.href);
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
