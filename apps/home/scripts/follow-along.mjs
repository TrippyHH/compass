import { prepareLibrary } from "./guide-library.mjs";
import { readFile, readdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { catalog, generateGuides } from "./lesson-guides.mjs";
import { zipSync } from "fflate";

const source = path.resolve(import.meta.dirname, "../../../docs/guides/follow-along");
const output = path.resolve(import.meta.dirname, "../public/follow-along");

export async function prepareFollowAlong(dest = output, sync = false) {
  const { rows, data } = await catalog();
  await prepareLibrary(dest, sync);
  await generateGuides(dest, rows, sync);
  const files = {
    "compass-practice/.agents/skills/compass-prepare/references/lessons.json": Buffer.from(data),
  };
  const assets = path.join(source, "assets");
  for (const entry of await readdir(assets, { recursive: true, withFileTypes: true })) {
    if (!entry.isFile()) continue;
    const name = path
      .relative(assets, path.join(entry.parentPath, entry.name))
      .split(path.sep)
      .join("/");
    if (
      !/^(README\.md|(?:skills|prompts)\/.+\.(?:md|py|yaml|mjs))$/u.test(name) ||
      name
        .split("/")
        .some((part) => part.startsWith(".") || part === "__pycache__" || part === "evals")
    )
      continue;
    const data = await readFile(path.join(assets, name));
    if (name === "README.md") {
      files["compass-practice/README.md"] = Buffer.from(
        data.toString("utf8").replace(/\]\((skills|prompts)\//g, "](.agents/$1/"),
      );
    } else {
      files["compass-practice/.agents/" + name] = data;
    }
  }
  const sorted = Object.fromEntries(Object.entries(files).sort(([a], [b]) => (a < b ? -1 : 1)));
  await writeFile(
    path.join(dest, "compass-follow-along.zip"),
    zipSync(sorted, { os: 3, attrs: 0o100644 << 16, mtime: new Date(2020, 0, 1) }),
  );
}

if (import.meta.main) await prepareFollowAlong(output, process.argv.includes("--sync"));
