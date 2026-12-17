// 在本机预览第 37 课。仅开放原型静态文件和页面用到的依赖。
import { createServer } from "node:http";
import { readFile, readdir } from "node:fs/promises";
import { extname, resolve } from "node:path";

const root = resolve(import.meta.dirname, "../../../..");
const prototype = resolve(import.meta.dirname, "../../spec/prototype");
const routes = new Map([["/", resolve(prototype, "index.html")]]);
const types = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".svg": "image/svg+xml",
};
for (const entry of await readdir(prototype, { withFileTypes: true })) {
  if (entry.isFile() && Object.hasOwn(types, extname(entry.name)))
    routes.set("/" + entry.name, resolve(prototype, entry.name));
}
routes.set("/_ui/base.css", resolve(root, "mai-specs/_ui/base.css"));
const logo = "docs/assets/readme/compass-logo.svg";
routes.set("/" + logo, resolve(root, logo));
const port = Number(process.env.PORT || 8370);
createServer(async (req, res) => {
  if (!["GET", "HEAD"].includes(req.method)) return res.writeHead(405).end();
  const file = routes.get(req.url.split("?")[0]);
  if (!file) return res.writeHead(404).end();
  try {
    const data = await readFile(file);
    res.writeHead(200, {
      "Content-Type": types[extname(file)],
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
    });
    res.end(req.method === "GET" ? data : undefined);
  } catch {
    res.writeHead(404).end();
  }
}).listen(port, "127.0.0.1", () => console.log("http://127.0.0.1:" + port + "/#sets/answer/gold"));
