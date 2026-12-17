// Local reading edition. Keep diff markers, original text and copy payloads intact.
import { readFile, rename, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { renderCourseEdition } from "../../../../scripts/course-design/reader.mjs";

const edition = fileURLToPath(new URL("edition.json", import.meta.url));
const output = await renderCourseEdition(edition);
const html = await readFile(output, "utf8");
const css = await readFile(new URL("diff.css", import.meta.url), "utf8");
if (!html.includes("hljs-addition") || !html.includes("hljs-deletion")) {
  throw new Error("Expected highlighted prompt changes in the reading edition");
}
const staged = output + "." + process.pid + ".tmp";
await writeFile(
  staged,
  html.replace("</head>", () => '<style id="prompt-diff">' + css + "</style></head>"),
  { flag: "wx" },
);
await rename(staged, output);
console.log(output);
