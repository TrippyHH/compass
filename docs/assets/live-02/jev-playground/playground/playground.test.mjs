import test from 'node:test';
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { request as httpRequest } from 'node:http';
import { scenarios, optimizedRequest, baselineRequest, expectedOptimized } from './scenarios.mjs';
import { validateRequest, normalizeJev, normalizeDeepseek, deepseekRequest, grade, summarize, pairedRun, callProvider, combinationCheck } from './core.mjs';
import { createPlaygroundServer } from './server.mjs';

// Deliberately synthetic API fixtures for software checks, never shown as live results.
function jevFixture(request, values = expectedOptimized) {
  return { model: 'test-jev', answers: Object.fromEntries(Object.entries(request.questions).map(([id, q]) => {
    const value = values[id];
    return [id, q.type === 'noul' ? { type: 'noul', noul: value ? 0.99 : 0.01 } : { type: 'choice', choice: value, confidence: 1, probabilities: Object.fromEntries(Object.keys(q.criteria).map(k => [k, k === value ? 1 : 0])) }];
  })), usage: { input_tokens: 10, output_tokens: 5 } };
}
test('ecommerce comparison changes only question and option wording, with a reachable identical target', () => {
  for (const scenario of scenarios) assert.equal(validateRequest(scenario.body), scenario.body);
  assert.equal(scenarios.length, 7);
  const before = baselineRequest(), after = optimizedRequest();
  assert.equal(before.model, after.model);
  assert.deepEqual(before.state, after.state);
  assert.deepEqual(Object.keys(before.questions), ['route']);
  assert.deepEqual(Object.keys(after.questions), ['route']);
  assert.equal(before.questions.route.type, 'choice');
  assert.equal(after.questions.route.type, 'choice');
  assert.deepEqual(Object.keys(before.questions.route.criteria), Object.keys(after.questions.route.criteria));
  assert.notEqual(before.questions.route.instructions, after.questions.route.instructions);
  for (const key of Object.keys(before.questions.route.criteria)) assert.notEqual(before.questions.route.criteria[key], after.questions.route.criteria[key]);
  for (const body of [before, after]) assert.deepEqual(normalizeJev(jevFixture(body), body), expectedOptimized);
  assert.deepEqual(scenarios.find(s => s.id === 'baseline').expected, scenarios.find(s => s.id === 'optimized').expected);
  assert.equal(grade({ route: 'exchange' }, expectedOptimized), false);
  before.state.facts.inspection = 'complete';
  assert.equal(optimizedRequest().state.facts.inspection, 'pending');
});
test('JEV and DeepSeek normalize to the same business output without comparing invented probabilities', () => {
  const request = optimizedRequest();
  const actual = normalizeJev(jevFixture(request), request);
  assert.deepEqual(actual, expectedOptimized);
  const ds = { choices: [{ finish_reason: 'stop', message: { content: JSON.stringify({ answers: expectedOptimized }) } }] };
  assert.deepEqual(normalizeDeepseek(ds, request), actual);
  assert.equal(combinationCheck(actual), null);
  const payload = deepseekRequest(request, 'deepseek-flash');
  assert.deepEqual(JSON.parse(payload.messages[1].content), { state: request.state, questions: request.questions });
  assert.equal(payload.response_format.type, 'json_object');
  assert.equal(payload.thinking.type, 'disabled');
  assert.ok(!payload.messages[0].content.includes(JSON.stringify(expectedOptimized)));
});
test('invalid, missing, out-of-range, truncated and unexpected answers cannot count as valid', () => {
  const request = optimizedRequest();
  for (const mutate of [raw => { delete raw.answers.route; }, raw => { raw.answers.route.confidence = 2; }, raw => { raw.answers.route.choice = 'unknown'; }, raw => { raw.answers.route.probabilities.quality_review = 0.2; }, raw => { raw.answers.route.type = 'noul'; }, raw => { raw.answers.route.choice = 'refund'; }]) {
    const raw = jevFixture(request); mutate(raw); assert.throws(() => normalizeJev(raw, request));
  }
  assert.throws(() => normalizeDeepseek({ choices: [{ finish_reason: 'length', message: { content: '{}' } }] }, request));
  assert.throws(() => normalizeDeepseek({ choices: [{ finish_reason: 'stop', message: { content: '{oops' } }] }, request));
  assert.throws(() => normalizeDeepseek({ choices: [{ finish_reason: 'stop', message: { content: JSON.stringify({ answers: { route: false } }) } }] }, request));
});
test('Noul rejects out-of-range probability and non-boolean business answers', () => {
  const request = scenarios.find(s => s.id === 'noul').body;
  assert.equal(normalizeJev({answers: {needs_human: {type: 'noul', noul: 0.8}}}, request).needs_human, true);
  assert.throws(() => normalizeJev({answers: {needs_human: {type: 'noul', noul: 2}}}, request));
  assert.throws(() => normalizeDeepseek({choices: [{finish_reason: 'stop', message: {content: '{"answers":{"needs_human":"true"}}'}}]}, request));
});
test('Score preserves weighted index; malformed score distribution is rejected', () => {
  const request = scenarios.find(s => s.id === 'score').body;
  const raw = { answers: { priority: { type: 'score', score: 1.2, probabilities: { 0: 0, 1: 0.8, 2: 0.2 }, legend: { 0: '普通', 1: '优先', 2: '紧急' }, confidence: 0.7 } } };
  assert.equal(normalizeJev(raw, request).priority, 1.2);
  raw.answers.priority.score = 2;
  assert.throws(() => normalizeJev(raw, request));
});
test('paired trials overlap, exclude warmup, preserve independent failures and stop future rounds', async () => {
  let inFlight = 0, peak = 0;
  const jobs = ['jev', 'deepseek'].map(id => ({ id, run: async () => { inFlight++; peak = Math.max(peak, inFlight); await new Promise(r => setTimeout(r, 5)); inFlight--; return { ok: id === 'jev', ms: 10 }; } }));
  const observed = [];
  const records = await pairedRun({ rounds: 3, warmup: 1, jobs, onRecord: r => observed.push(r) });
  assert.equal(peak, 2); assert.equal(records.length, 6); assert.equal(observed.length, 8);
  assert.equal(records.filter(r => !r.ok).length, 3);
  const controller = new AbortController();
  const cancelled = await pairedRun({ rounds: 10, jobs, signal: controller.signal, onRecord: () => controller.abort() });
  assert.equal(cancelled.length, 2);
});
test('summary excludes invalid latency and counts failed judged requests in the denominator', () => {
  assert.deepEqual(summarize([{ ok: true, pass: true, ms: 20 }, { ok: true, pass: false, ms: 40 }, { ok: false, pass: false, ms: 60000 }]), { attempted: 3, valid: 2, failed: 1, graded: 3, correct: 1, median: 20, p95: 40 });
  assert.equal(summarize([]).median, null);
});
test('HTTP failures, non-JSON bodies, timeout and cancellation produce visible failures', async () => {
  const request = optimizedRequest();
  const args = { provider: 'jev', request, body: request, key: 'test-only' };
  for (const [status, body] of [[401, '{}'], [429, '{}'], [200, '<html>oops</html>'], [200, '{}']]) {
    const result = await callProvider({ ...args, fetchImpl: async () => new Response(body, { status }) });
    assert.equal(result.ok, false); assert.equal(result.httpStatus, status);
  }
  const blockedFetch = (_, { signal }) => new Promise((_, reject) => { if (signal.aborted) reject(new DOMException('aborted', 'AbortError')); else signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')), { once: true }); });
  assert.match((await callProvider({ ...args, fetchImpl: blockedFetch, timeoutMs: 5 })).error, /超过/);
  const controller = new AbortController(); controller.abort();
  assert.match((await callProvider({ ...args, fetchImpl: blockedFetch, signal: controller.signal })).error, /停止/);
});
test('local relay serves the site, forwards only fixed official destinations, blocks foreign origins and private files', async t => {
  const forwarded = [];
  const server = createPlaygroundServer({ fetchImpl: async (url, options) => { forwarded.push({ url, options }); return new Response('{"model":"test"}', { status: 200 }); } });
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  t.after(() => new Promise(resolve => { server.close(resolve); server.closeAllConnections(); }));
  const base = `http://127.0.0.1:${server.address().port}`;
  assert.equal((await fetch(base + '/playground/')).status, 200);
  assert.match(await (await fetch(base + '/')).text(), /Playground/);
  for (const path of ['/playground/server.mjs', '/playground/playground.test.mjs', '/.env', '/README.md', '/%2e%2e/package.json']) assert.equal((await fetch(base + path)).status, 404);
  const args = { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer synthetic-test-key', Origin: base }, body: JSON.stringify(optimizedRequest()) };
  assert.equal((await fetch(base + '/api/jev', args)).status, 200);
  assert.equal(forwarded[0].url, 'https://api.typesafe.ai/v1/systemone');
  assert.equal(forwarded[0].options.body, args.body);
  assert.equal((await fetch(base + '/api/jev', { ...args, headers: { ...args.headers, Origin: 'https://other.example' } })).status, 403);
  assert.equal((await fetch(base + '/api/custom', args)).status, 404);
  assert.equal((await fetch(base + '/api/jev', { ...args, body: 'x'.repeat(270000) })).status, 413);
  assert.equal(forwarded.length, 1);
  // Send a UTF-8 code point across TCP writes: forwarding must preserve the text.
  const encoded = Buffer.from(JSON.stringify({ state: '鞋', questions: {} }));
  const split = encoded.indexOf(Buffer.from('鞋')) + 1;
  await new Promise((resolve, reject) => {
    const req = httpRequest(base + '/api/jev', { method: 'POST', headers: args.headers }, res => { res.resume(); res.on('end', resolve); });
    req.on('error', reject); req.write(encoded.subarray(0, split)); setTimeout(() => req.end(encoded.subarray(split)), 5);
  });
  assert.equal(forwarded[1].options.body, encoded.toString());
});

function streamFixture({ complete = true, finish = 'stop' } = {}) {
  const content = JSON.stringify({ answers: expectedOptimized });
  const chunks = [': keep-alive\r\n\r\n', ...[content.slice(0, 20), content.slice(20)].map(part => `data: ${JSON.stringify({ model: 'ds-stream-test', choices: [{ index: 0, delta: { content: part }, finish_reason: null }] })}\r\n\r\n`),
    `data: ${JSON.stringify({ choices: [{ index: 0, delta: {}, finish_reason: finish }], usage: { completion_tokens: 22 } })}\n\n`, ...(complete ? ['data: [DONE]\n\n'] : [])];
  return chunks;
}
function responseStream(chunks) {
  return new Response(new ReadableStream({ start(controller) {
    const bytes = new TextEncoder().encode(chunks.join(''));
    // Fragment fields, CRLF, and UTF-8 deliberately across small transport chunks.
    for (let i = 0; i < bytes.length; i += 3) controller.enqueue(bytes.slice(i, i + 3));
    controller.close();
  } }), { headers: { 'Content-Type': 'text/event-stream' } });
}
test('DeepSeek streaming preserves SSE and incremental content, usage, and separate timing', async () => {
  const request = optimizedRequest(), body = deepseekRequest(request, 'ds-test'), seen = [];
  assert.equal(body.stream, true); assert.equal(body.stream_options.include_usage, true);
  const result = await callProvider({ provider: 'deepseek', key: 'test-key', request, body, fetchImpl: async () => responseStream(streamFixture()), onProgress: event => seen.push(event.raw.content) });
  assert.equal(result.ok, true); assert.deepEqual(result.answers, expectedOptimized);
  assert.ok(seen.some(s => s.length > 0 && s.length < result.raw.content.length));
  assert.equal(result.raw.events.length, 3); assert.equal(result.raw.usage.completion_tokens, 22);
  assert.equal(result.raw.wire, streamFixture().join(''));
  assert.ok(result.firstByteMs <= result.firstContentMs && result.firstContentMs <= result.ms);
});
test('truncated, malformed, and cancelled SSE retain partial output and fail validation', async () => {
  const request = optimizedRequest(), body = deepseekRequest(request, 'ds-test');
  for (const chunks of [streamFixture({ complete: false }), streamFixture({ finish: 'length' }), ['data: {broken}\n\n']]) {
    const result = await callProvider({ provider: 'deepseek', key: 'test', request, body, fetchImpl: async () => responseStream(chunks) });
    assert.equal(result.ok, false); assert.ok(result.raw.wire.length > 0);
  }
  const controller = new AbortController();
  const result = await callProvider({ provider: 'deepseek', key: 'test', request, body, signal: controller.signal,
    fetchImpl: async (_, { signal }) => new Response(new ReadableStream({ start(stream) {
      stream.enqueue(new TextEncoder().encode('data: {"choices":[{"index":0,"delta":{"content":"部分中文"}}]}\n\n'));
      signal.addEventListener('abort', () => stream.error(new DOMException('Aborted', 'AbortError')), { once: true });
    } }), { headers: { 'Content-Type': 'text/event-stream' } }),
    onProgress: event => { if (event.raw.content) controller.abort(); } });
  assert.equal(result.ok, false); assert.match(result.error, /停止/); assert.equal(result.raw.content, '部分中文');
});
test('SSE parser handles split Chinese bytes, multi-line data and ignored comments', async () => {
  const { readDeepseekStream } = await import('./stream.mjs');
  const raw = { events: [], wire: '', content: '', reasoning: '', done: false };
  const text = ': heartbeat\r\n\r\ndata: {"model":"test",\r\ndata: "choices":[{"index":0,"delta":{"content":"换货 🧡"},"finish_reason":"stop"}]}\r\n\r\ndata: [DONE]\r\n\r\n';
  await readDeepseekStream(responseStream([text]), raw);
  assert.equal(raw.content, '换货 🧡'); assert.equal(raw.wire, text); assert.equal(raw.done, true);
});
test('relay forwards SSE bytes before upstream completion and aborts upstream when browser disconnects', async t => {
  let stream, upstreamSignal;
  const server = createPlaygroundServer({ fetchImpl: async (_, options) => {
    upstreamSignal = options.signal;
    return new Response(new ReadableStream({ start(controller) { stream = controller; controller.enqueue(new TextEncoder().encode('data: {"choices":[]}\n\n')); } }), { headers: { 'Content-Type': 'text/event-stream' } });
  } });
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  t.after(() => new Promise(resolve => { server.close(resolve); server.closeAllConnections(); }));
  const base = `http://127.0.0.1:${server.address().port}`;
  const controller = new AbortController();
  const response = await fetch(base + '/api/deepseek', { method: 'POST', headers: { Origin: base, Authorization: 'Bearer test', 'Content-Type': 'application/json' }, body: '{"stream":true}', signal: controller.signal });
  assert.match(response.headers.get('content-type'), /text\/event-stream/);
  const reader = response.body.getReader();
  const first = await Promise.race([reader.read(), new Promise((_, reject) => { const timer = setTimeout(() => reject(new Error('relay buffered stream')), 1000); timer.unref(); })]);
  assert.match(new TextDecoder().decode(first.value), /data:/);
  controller.abort(); await reader.cancel().catch(() => {});
  await new Promise(resolve => setTimeout(resolve, 20));
  assert.equal(upstreamSignal.aborted, true);
  try { stream.close(); } catch { /* cancellation already closed the stream */ }
});
