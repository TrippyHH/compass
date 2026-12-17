import { readFileSync, writeFileSync } from "node:fs";
import "./worksheets.mjs";
const at = (name) => new URL(name, import.meta.url);
const edition = JSON.parse(readFileSync(at("edition.json"), "utf8"));
const source = readFileSync(at(edition.source), "utf8");
const start = source.indexOf("## 1. 总体方案");
const end = source.indexOf("## 8. 实施切片");
if (start < 0 || end < start) throw new Error("核对主文的阅读版章节边界");
let body = source.slice(start, end).trim();
const fence = String.fromCharCode(96).repeat(3);
for (const [name, spec] of Object.entries(edition.code)) {
  const pos = body.indexOf(spec.contains);
  const i = body.lastIndexOf(fence + spec.language, pos);
  const j = body.indexOf("\n" + fence, pos);
  if (pos < 0 || i < 0 || j < pos) throw new Error("未找到示例 " + name);
  body = body.slice(0, i) + "{{code:" + name + "}}" + body.slice(j + 4);
}
// Mermaid ER 的纯 SVG 模式默认让连线文字与背景继承同一个填充色。
body = body.replaceAll(
  "\nerDiagram\n",
  '\n%%{init: {"themeCSS": ".edgeLabel .label text { fill: #20372a } .edgeLabel rect.background { fill: #fff }"}}%%\nerDiagram\n',
);
const afterword = `
## 8. 首次试交付

从 A01 规划的九道题中选七道，脚本预检后写入四份草稿，完成八份成员资料。其余两题进入第二轮。分流核对 C008 和 C009，记忆核对 C021 和 C028，搜索核对 C080，回答核对 C049、C076 和 C080。由第二位获权成员按版重开四份集合，检查 C080 两种判据、C028 的禁返项和 E04 的两种题型。

之后核对验证批次与隔离的独立测试母题。保留逐集缺口、当时的确认依据和可用范围。发布记录回答“当时冻结了什么”，当前可用性回答“今天能否继续使用”。

本次本地验收先用 7 道题完成 8 份机器独立核验，修正 C076 的权限描述后，由教学账号自动化演练签认和发布。四集各有可重开的 v1。再补 149 道验证题，v2 草稿合计 156 题、168 个成员。另 104 道题、112 个成员导入独立私有库，曝光资格待核。后续教学主库在验证组另加 12 个长对话成员，达到 180 个验证成员。测试组只显示 112 个成员的汇总。公开复建覆盖原始 168 个验证成员，测试实题、长对话增补和私有材料单独保管。全量发布前仍需人工复核。
`;
writeFileSync(at(edition.guide), body + "\n" + afterword);
