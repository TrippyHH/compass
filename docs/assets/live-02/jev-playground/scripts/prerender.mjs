import { readFile, writeFile, mkdir, cp } from "node:fs/promises";
import { dirname } from "node:path";
import { render } from "../.ssr/entry-server.js";
const shell = await readFile("dist/index.html", "utf8");
for (const [path, title] of [
  ["/index.html", "Jev 与决策 AI"],
  ["/topics/api-comparison.html", "决策 API 对照"],
  ["/topics/applications.html", "决策模型的企业应用场景"],
  ["/topics/tuning.html", "决策模型怎么调优"],
  ["/playground/index.html", "JEV Playground"],
  ["/decision-output-lab/index.html", "决策输出实验室"],
  ["/decision-output-lab/index-light.html", "决策输出实验室"],
  ["/components.html", "组件与状态"],
]) {
  const out = "dist" + path;
  await mkdir(dirname(out), { recursive: true });
  await writeFile(
    out,
    shell
      .replaceAll('="./assets/', path.split("/").length > 2 ? '="../assets/' : '="./assets/')
      .replace('<div id="root"></div>', `<div id="root">${await render(path)}</div>`)
      .replace(/<title>.*?<\/title>/, `<title>${title}｜直播课 02</title>`),
  );
}
await cp("images", "dist/images", { recursive: true });
await cp("THIRD_PARTY.md", "dist/THIRD_PARTY.txt");
console.log("Prerendered 8 routes; articles readable without JavaScript.");
