import { readFile, writeFile } from "node:fs/promises";
const tokens = JSON.parse(
  await readFile("design-system/bxy-design-tokens.json", "utf8"),
);
await writeFile(
  "design-system/project-tokens.css",
  "/* Generated from bxy-design-tokens.json project.web. Do not edit. */\n:root {\n" +
    Object.entries(tokens.project.web)
      .map(([k, v]) => `  ${k}: ${v};`)
      .join("\n") +
    "\n}\n",
);
