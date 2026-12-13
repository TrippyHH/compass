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
  const setup = html.match(/<section id="setup"[^>]*>([\s\S]*?)<\/section>\s*<section id="help"/);
  assert.ok(setup, "The installation guide should immediately precede Q&A");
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
  assert.equal(names.filter((n) => n.endsWith("/SKILL.md")).length, 4);
  assert.equal(names.filter((n) => /\/prompts\/\d.*\.md$/.test(n)).length, 17);
  const readme = Buffer.from(files["compass-practice/README.md"]).toString("utf8");
  assert.match(readme, /@compass-prepare/);
  for (const progress of ["first", "resume", "next"]) {
    assert.ok(setup[1].includes(`data-progress="${progress}"`));
  }
  for (const combo of ["AX", "AY", "BX", "BY"]) {
    assert.ok(setup[1].includes(`data-combo="${combo}"`));
    const row = readme.split("\n").find((line) => line.startsWith("| " + combo));
    assert.ok(row?.includes(combo[0] === "A" ? "11 课" : "24 课"));
    assert.ok(row.includes(combo[1] === "X" ? "@compass-from-prd" : "@compass-from-design"));
  }
  assert.ok(!readme.includes("`/skills`"));
  for (const [, link] of readme.matchAll(/\]\(([^)]+)\)/g)) {
    assert.ok(files["compass-practice/" + link], link);
  }
  for (const name of names) {
    if (name === "compass-practice/README.md") continue;
    assert.match(name, /^compass-practice\/\.agents\/(skills|prompts)\//);
    const source = path.resolve(
      import.meta.dirname,
      "../../../docs/guides/follow-along/assets",
      name.slice("compass-practice/.agents/".length),
    );
    assert.deepEqual(Buffer.from(files[name]), await readFile(source));
  }
});
