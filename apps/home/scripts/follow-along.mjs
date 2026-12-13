import { mkdir, readFile, readdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { zipSync } from "fflate";

const source = path.resolve(import.meta.dirname, "../../../docs/guides/follow-along");
const output = path.resolve(import.meta.dirname, "../public/follow-along");

export async function prepareFollowAlong(dest = output) {
  const files = {};
  const assets = path.join(source, "assets");
  const docs = ["连续跟课手册.md", "按课选练手册.md", "AI跟课手册（纯Prompt版）.md"];
  for (const entry of await readdir(assets, { recursive: true, withFileTypes: true })) {
    if (!entry.isFile()) continue;
    const name = path
      .relative(assets, path.join(entry.parentPath, entry.name))
      .split(path.sep)
      .join("/");
    if (
      !/^(README\.md|(?:skills|prompts)\/.+\.(?:md|py|yaml|mjs))$/u.test(name) ||
      name.split("/").some((part) => part.startsWith(".") || part === "__pycache__")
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
    if (name.endsWith(".md")) docs.push("assets/" + name);
  }
  for (const doc of docs) {
    const target = path.join(dest, doc);
    await mkdir(path.dirname(target), { recursive: true });
    await writeFile(target, await readFile(path.join(source, doc)));
  }
  const sorted = Object.fromEntries(Object.entries(files).sort(([a], [b]) => (a < b ? -1 : 1)));
  await writeFile(
    path.join(dest, "compass-follow-along.zip"),
    zipSync(sorted, { os: 3, attrs: 0o100644 << 16, mtime: new Date(2020, 0, 1) }),
  );
}

if (import.meta.main) await prepareFollowAlong();
