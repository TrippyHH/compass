import { zipSync } from "fflate";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { buildComposer } from "../../../docs/assets/lesson-02/agent-architecture-composer/scripts/composer.mjs";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { cp, mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const app = fileURLToPath(new URL("../", import.meta.url));
const sources = path.resolve(app, "../../docs/assets");
const resources = path.join(app, "public/resources");
const composer = path.join(sources, "lesson-02/agent-architecture-composer");
const live = path.join(sources, "live-02/jev-playground");

buildComposer((directory, output) => {
  const files = {};
  for (const entry of readdirSync(directory, { recursive: true, withFileTypes: true })) {
    if (!entry.isFile()) continue;
    const file = path.join(entry.parentPath, entry.name);
    files[path.relative(directory, file).split(path.sep).join("/")] = readFileSync(file);
  }
  writeFileSync(output, zipSync(files, { mtime: new Date(2020, 0, 1) }));
});
const lesson = path.join(resources, "lesson-02");
await mkdir(lesson, { recursive: true });
for (const file of ["index.html", "agent-architecture-composer-skill.zip", "ICON-LICENSE.txt"]) {
  await cp(path.join(composer, "dist", file), path.join(lesson, file));
}

// Keep the live site's locked toolchain separate from the Home workspace.
const cache = path.resolve(app, "../../work/home-live-02");
await mkdir(cache, { recursive: true });
const stamp = path.join(cache, "node_modules/.compass-lock");
const hash = createHash("sha256");
for (const file of ["package.json", "package-lock.json"]) {
  const bytes = await readFile(path.join(live, file));
  hash.update(bytes);
  await writeFile(path.join(cache, file), bytes);
}
const digest = hash.digest("hex");
if (!existsSync(stamp) || (await readFile(stamp, "utf8")) !== digest) {
  execFileSync("npm", ["ci", "--no-audit", "--no-fund"], { cwd: cache, stdio: "inherit" });
  await writeFile(stamp, digest);
}
// Keep the standalone site's local relay build intact.
const staging = await mkdtemp(path.join(cache, "site-"));
try {
  await cp(live, staging, {
    recursive: true,
    filter: (file) =>
      !["node_modules", ".ssr", "dist"].includes(path.basename(file)) &&
      !path.basename(file).startsWith(".env"),
  });
  execFileSync("npm", ["run", "build"], {
    cwd: staging,
    stdio: "inherit",
    env: { ...process.env, VITE_COMPASS_STATIC: "1" },
  });
  const dest = path.join(resources, "live-02");
  await rm(dest, { recursive: true, force: true });
  await cp(path.join(staging, "dist"), dest, { recursive: true });
} finally {
  await rm(staging, { recursive: true, force: true });
}
