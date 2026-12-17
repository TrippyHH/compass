// Localhost relay with private, user-authorized credential storage outside the repository.
import { createServer } from 'node:http';
import { readFile, realpath } from 'node:fs/promises';
import { dirname, extname, resolve, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { Readable } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import { endpoints } from './core.mjs';
import { credentialStore } from './credentials.mjs';
import { historyStore } from './history-store.mjs';
import { deepseekModelsEndpoint } from './models.mjs';
import { providerTransport, relayFailure } from './network.mjs';

const siteRoot = resolve(dirname(fileURLToPath(import.meta.url)), '../dist');
const types = { '.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8', '.mjs': 'text/javascript; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.png': 'image/png', '.svg': 'image/svg+xml', '.jpg': 'image/jpeg', '.webp': 'image/webp', '.zip': 'application/zip', '.json': 'application/json', '.py': 'text/plain; charset=utf-8', '.ts': 'text/plain; charset=utf-8', '.txt': 'text/plain; charset=utf-8', '.md': 'text/plain; charset=utf-8', '.csv': 'text/csv; charset=utf-8' };
const json = (res, status, value) => { res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' }); res.end(JSON.stringify(value)); };

export function createPlaygroundServer({ fetchImpl, credentialsPath, historyPath } = {}) {
  const transport = fetchImpl ? null : providerTransport();
  const upstreamFetch = fetchImpl ?? transport.fetch;
  const credentials = credentialStore(credentialsPath);
  const history = historyStore(historyPath ?? resolve(dirname(credentials.path), 'history.jsonl'));
  const config = async () => {
    const keys = await credentials.read();
    return { relay: 'jev-playground-local', credentialsPath: credentials.path, saved: { jev: Boolean(keys.jev), deepseek: Boolean(keys.deepseek) } };
  };
  const server = createServer(async (req, res) => {
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Referrer-Policy', 'no-referrer');
    const port = req.socket.localPort;
    const allowedHosts = [`127.0.0.1:${port}`, `localhost:${port}`];
    if (!allowedHosts.includes(req.headers.host)) return json(res, 403, { error: 'Local host required' });
    const origin = `http://${req.headers.host}`;
    let pathname;
    try { pathname = decodeURIComponent(new URL(req.url, origin).pathname); } catch { return json(res, 400, { error: 'Invalid URL' }); }
    if (pathname === '/api/playground-config' && req.method === 'GET') {
      try { return json(res, 200, await config()); } catch (error) { return json(res, 500, { error: error.message }); }
    }
    if (pathname === '/api/history') {
      if (req.method === 'GET') {
        try { return json(res, 200, { records: await history.read(), path: history.path }); }
        catch { return json(res, 500, { error: '历史记录读取失败，请检查文件；原数据未覆盖。' }); }
      }
      if (req.method !== 'POST') return json(res, 405, { error: 'GET or POST required' });
      if (req.headers.origin !== origin) return json(res, 403, { error: 'Same-origin request required' });
      if (!req.headers['content-type']?.startsWith('application/json')) return json(res, 415, { error: 'JSON required' });
      try {
        const chunks = []; let size = 0;
        for await (const chunk of req) { size += chunk.length; if (size > 8192) return json(res, 413, { error: 'Record too large' }); chunks.push(chunk); }
        await history.append(JSON.parse(Buffer.concat(chunks).toString('utf8')));
        return json(res, 200, { saved: true });
      } catch { return json(res, 500, { error: '历史追加失败，可重试；原数据未覆盖。' }); }
    }
    if (pathname === '/api/credentials') {
      if (req.headers.origin !== origin) return json(res, 403, { error: 'Same-origin request required' });
      try {
        if (req.method === 'DELETE') await credentials.clear();
        else if (req.method === 'POST') {
          if (!req.headers['content-type']?.startsWith('application/json')) return json(res, 415, { error: 'JSON required' });
          const chunks = []; let size = 0;
          for await (const chunk of req) { size += chunk.length; if (size > 16384) { json(res, 413, { error: 'Configuration too large' }); req.resume(); return; } chunks.push(chunk); }
          await credentials.save(JSON.parse(Buffer.concat(chunks).toString('utf8')));
        } else return json(res, 405, { error: 'POST or DELETE required' });
        return json(res, 200, await config());
      } catch { return json(res, 500, { error: '密钥配置保存或清除失败，请检查文件权限和输入格式。' }); }
    }
    if (pathname.startsWith('/api/')) {
      const modelList = pathname === '/api/deepseek/models';
      const provider = modelList ? 'deepseek' : pathname.slice(5);
      if (!Object.hasOwn(endpoints, provider)) return json(res, 404, { error: 'Unknown route' });
      if (req.method !== 'POST') return json(res, 405, { error: 'POST required' });
      if (req.headers.origin !== origin) return json(res, 403, { error: 'Same-origin request required' });
      if (!req.headers['content-type']?.startsWith('application/json')) return json(res, 415, { error: 'JSON required' });
      let authorization = req.headers.authorization;
      if (!authorization) {
        try { const key = (await credentials.read())[provider]; if (key) authorization = `Bearer ${key}`; }
        catch (error) { return json(res, 500, { error: error.message }); }
      }
      if (!/^Bearer \S+$/.test(authorization ?? '')) return json(res, 401, { error: 'API key required' });
      let body = '', bytes = 0;
      const chunks = [];
      try {
        for await (const chunk of req) {
          bytes += chunk.length;
          if (bytes > 256 * 1024) { json(res, 413, { error: 'Request exceeds 256 KiB' }); req.resume(); return; }
          chunks.push(chunk);
        }
        // Concatenate bytes before decoding to preserve Chinese characters split across chunks.
        body = Buffer.concat(chunks).toString('utf8');
        const payload = JSON.parse(body);
        if (payload?.stream === true && provider !== 'deepseek') return json(res, 400, { error: 'JEV uses the documented JSON response contract' });
      } catch { return json(res, 400, { error: 'Invalid JSON body' }); }
      const controller = new AbortController();
      const close = () => { if (!res.writableEnded) controller.abort(); };
      res.on('close', close);
      const timer = setTimeout(() => controller.abort(), modelList ? 15000 : 65000);
      try {
        const upstream = await upstreamFetch(modelList ? deepseekModelsEndpoint : endpoints[provider], {
          method: modelList ? 'GET' : 'POST', headers: { 'Content-Type': 'application/json', Authorization: authorization },
          ...(modelList ? {} : { body }), redirect: 'error', signal: controller.signal,
        });
        if (!res.destroyed) {
          res.writeHead(upstream.status, {
            'Content-Type': upstream.headers.get('content-type') ?? 'application/json; charset=utf-8',
            'Cache-Control': 'no-store, no-transform', 'X-Accel-Buffering': 'no',
          });
          res.flushHeaders();
          if (upstream.body) await pipeline(Readable.fromWeb(upstream.body), res, { signal: controller.signal });
          else res.end();
        }
      } catch (error) {
        if (!res.destroyed) {
          if (res.headersSent) res.destroy();
          else { const failure = relayFailure(error, provider, controller.signal.aborted); json(res, failure.status, { code: failure.code, error: failure.error }); }
        }
      } finally { clearTimeout(timer); res.off('close', close); }
      return;
    }
    if (!['GET', 'HEAD'].includes(req.method)) return json(res, 405, { error: 'GET required' });
    if (pathname.split('/').some(part => part.startsWith('.') || ['server.mjs', 'history-store.mjs', 'credentials.mjs'].includes(part) || part.endsWith('.test.mjs'))) return json(res, 404, { error: 'Not found' });
    const candidate = resolve(siteRoot, `.${pathname.endsWith('/') ? `${pathname}index.html` : pathname}`);
    try {
      const file = await realpath(candidate);
      if (!file.startsWith(siteRoot + sep) || !types[extname(file)]) return json(res, 404, { error: 'Not found' });
      const content = await readFile(file);
      res.writeHead(200, { 'Content-Type': types[extname(file)], 'Cache-Control': 'no-store' }); res.end(req.method === 'HEAD' ? undefined : content);
    } catch { json(res, 404, { error: 'Not found' }); }
  });
  server.once('close', () => { void transport?.close().catch(() => {}); });
  return server;
}
if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  const port = Number(process.env.JEV_PLAYGROUND_PORT ?? 8787);
  const server = createPlaygroundServer();
  server.on('error', error => { console.error(error.code === 'EADDRINUSE' ? `端口 ${port} 已占用，请用 JEV_PLAYGROUND_PORT 指定其他端口。` : '本地服务启动失败。'); process.exitCode = 1; });
  server.listen(port, '127.0.0.1', () => console.log(`课程首页：http://127.0.0.1:${port}/\nPlayground：http://127.0.0.1:${port}/playground/\n只监听本机；密钥保存在仓库外的用户配置目录。按 Ctrl+C 关闭。`));
}
