import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, rm, stat, readFile, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { once } from 'node:events';
import { credentialStore } from './credentials.mjs';
import { createPlaygroundServer } from './server.mjs';

async function isolated(t) {
  const root = await mkdtemp(join(tmpdir(), 'jev-credentials-test-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  return join(root, 'config', 'credentials.json');
}
test('credentials merge, survive new store instances, restrict permissions and clear idempotently', async t => {
  const path = await isolated(t), store = credentialStore(path);
  assert.deepEqual(await store.read(), {});
  await Promise.all([store.save({ jev: 'fixture-jev' }), store.save({ deepseek: 'fixture-ds' })]);
  await store.save({ jev: 'fixture-updated' });
  assert.deepEqual(await credentialStore(path).read(), { jev: 'fixture-updated', deepseek: 'fixture-ds' });
  assert.equal((await stat(path)).mode & 0o777, 0o600);
  assert.equal((await stat(dirname(path))).mode & 0o777, 0o700);
  await store.clear(); await store.clear();
  await assert.rejects(stat(path), { code: 'ENOENT' });
});
test('invalid updates and corrupt configuration preserve the existing file', async t => {
  const path = await isolated(t), store = credentialStore(path);
  await store.save({ jev: 'fixture-original' });
  for (const patch of [{ jev: '' }, { deepseek: 'line\nbreak' }, { jev: 'a'.repeat(4097) }, { other: 'value' }, []]) await assert.rejects(store.save(patch));
  assert.equal((await store.read()).jev, 'fixture-original');
  await writeFile(path, '{broken');
  await assert.rejects(store.save({ jev: 'fixture-new' }));
  assert.equal(await readFile(path, 'utf8'), '{broken');
  await store.clear();
  await store.save({ deepseek: 'fixture-recovered' });
  assert.equal((await store.read()).deepseek, 'fixture-recovered');
});
test('local API saves without returning secrets and reuses stored keys after a server restart', async t => {
  const credentialsPath = await isolated(t), forwarded = [];
  let server, base;
  const start = async () => {
    server = createPlaygroundServer({ credentialsPath, fetchImpl: async (url, options) => { forwarded.push(options.headers.Authorization); return new Response('{"ok":true}'); } });
    server.listen(0, '127.0.0.1'); await once(server, 'listening');
    base = `http://127.0.0.1:${server.address().port}`;
  };
  const stop = () => new Promise(resolve => { server.close(resolve); server.closeAllConnections(); });
  await start(); t.after(stop);
  const send = (path, method = 'POST', body = {}, extra = {}) => fetch(base + path, { method, headers: { Origin: base, 'Content-Type': 'application/json', ...extra }, ...(method === 'POST' ? { body: JSON.stringify(body) } : {}) });
  let response = await send('/api/credentials', 'POST', { jev: 'fixture-server-jev', deepseek: 'fixture-server-ds' });
  assert.equal(response.status, 200);
  let config = await response.json();
  assert.deepEqual(config.saved, { jev: true, deepseek: true });
  assert.equal(config.credentialsPath, credentialsPath);
  assert.ok(!JSON.stringify(config).includes('fixture-server'));
  await stop(); await start();
  config = await (await fetch(base + '/api/playground-config')).json();
  assert.deepEqual(config.saved, { jev: true, deepseek: true });
  assert.ok(!JSON.stringify(config).includes('fixture-server'));
  assert.equal((await send('/api/jev')).status, 200);
  assert.equal((await send('/api/deepseek')).status, 200);
  assert.deepEqual(forwarded, ['Bearer fixture-server-jev', 'Bearer fixture-server-ds']);
  assert.equal((await send('/api/credentials', 'DELETE', {}, { Origin: 'https://foreign.example' })).status, 403);
  assert.equal((await send('/api/jev', 'POST', {}, { Origin: 'https://foreign.example' })).status, 403);
  assert.equal((await send('/api/credentials', 'POST', { jev: 'a'.repeat(17000) })).status, 413);
  assert.equal((await fetch(base + '/playground/credentials.json')).status, 404);
  assert.equal((await send('/api/credentials', 'DELETE')).status, 200);
  assert.equal((await send('/api/jev')).status, 401);
  assert.deepEqual((await (await fetch(base + '/api/playground-config')).json()).saved, { jev: false, deepseek: false });
  await assert.rejects(stat(credentialsPath), { code: 'ENOENT' });
});
