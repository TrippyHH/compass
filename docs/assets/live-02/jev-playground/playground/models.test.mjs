import test from 'node:test';
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdtemp, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { parseModels, loadDeepseekModels, deepseekModelsEndpoint } from './models.mjs';
import { createPlaygroundServer } from './server.mjs';
import { credentialStore } from './credentials.mjs';
import { deepseekRequest } from './core.mjs';
import { optimizedRequest } from './scenarios.mjs';

test('all model IDs, including new ones, are selectable and preserve their exact request ID', () => {
  const models = parseModels({ data: [{ id: 'deepseek-flash', name: 'Flash' }, { id: 'future-test-model' }, { id: 'deepseek-flash', name: 'Updated name' }] });
  assert.deepEqual(models, [{ id: 'deepseek-flash', name: 'Updated name' }, { id: 'future-test-model', name: 'future-test-model' }]);
  for (const { id } of models) {
    const request = deepseekRequest(optimizedRequest(), id);
    assert.equal(request.model, id); assert.equal(request.stream, true); assert.equal(request.response_format.type, 'json_object');
  }
  assert.deepEqual(parseModels({ data: [] }), []);
  for (const invalid of [{}, { data: {} }, { data: [{ id: '' }] }, { data: [null] }]) assert.throws(() => parseModels(invalid));
});
test('model discovery supports saved-key relay and direct mode with visible failures', async () => {
  let observed;
  const fake = async (url, options) => { observed = { url, options }; return Response.json({ data: [{ id: 'future-test-model' }] }); };
  assert.equal((await loadDeepseekModels({ proxy: true, fetchImpl: fake }))[0].id, 'future-test-model');
  assert.equal(observed.url, '../api/deepseek/models'); assert.equal(observed.options.method, 'POST'); assert.equal(observed.options.headers.Authorization, undefined);
  await loadDeepseekModels({ key: 'fixture-model-key', fetchImpl: fake });
  assert.equal(observed.url, deepseekModelsEndpoint); assert.equal(observed.options.method, 'GET'); assert.equal(observed.options.body, undefined);
  assert.equal(observed.options.headers.Authorization, 'Bearer fixture-model-key');
  await assert.rejects(loadDeepseekModels(), /填写/);
  for (const status of [401, 429, 502]) await assert.rejects(loadDeepseekModels({ proxy: true, fetchImpl: async () => new Response('', { status }) }), /密钥|失败/);
  await assert.rejects(loadDeepseekModels({ proxy: true, fetchImpl: async () => Response.json({ wrong: [] }) }), /格式/);
});
test('model route uses saved DeepSeek key, fixed GET endpoint and existing relay restrictions', async t => {
  const root = await mkdtemp(join(tmpdir(), 'jev-models-test-')), credentialsPath = join(root, 'config', 'credentials.json');
  t.after(() => rm(root, { recursive: true, force: true }));
  const store = credentialStore(credentialsPath); await store.save({ deepseek: 'fixture-model-key' });
  let forwarded, status = 200;
  const server = createPlaygroundServer({ credentialsPath, fetchImpl: async (url, options) => { forwarded = { url, options }; return Response.json({ data: [{ id: 'future-test-model' }] }, { status }); } });
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  t.after(() => new Promise(r => { server.close(r); server.closeAllConnections(); }));
  const base = `http://127.0.0.1:${server.address().port}`;
  const send = (extra = {}, path = '/api/deepseek/models') => fetch(base + path, { method: 'POST', headers: { Origin: base, 'Content-Type': 'application/json', ...extra }, body: '{}' });
  const response = await send(); assert.equal(response.status, 200); assert.equal((await response.json()).data.length, 1);
  assert.equal(forwarded.url, deepseekModelsEndpoint); assert.equal(forwarded.options.method, 'GET'); assert.equal(forwarded.options.body, undefined);
  assert.equal(forwarded.options.headers.Authorization, 'Bearer fixture-model-key'); assert.equal(forwarded.options.redirect, 'error');
  assert.equal((await send({ Origin: 'https://foreign.example' })).status, 403);
  assert.equal((await send({}, '/api/deepseek/other')).status, 404);
  assert.equal((await fetch(base + '/api/deepseek/models')).status, 405);
  status = 429; assert.equal((await send()).status, 429);
  await store.clear(); assert.equal((await send()).status, 401);
});
