import test from 'node:test';
import assert from 'node:assert/strict';
import { independentRun, callProvider } from './core.mjs';
import { optimizedRequest, expectedOptimized } from './scenarios.mjs';
import { aggregateHistory, historyRecord } from './history-data.mjs';
import { historyStore } from './history-store.mjs';
import { createPlaygroundServer } from './server.mjs';
import { mkdtemp, rm, readFile, stat, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { once } from 'node:events';
const sample = (id, extra = {}) => ({ id, runId: 'run-test', createdAt: new Date().toISOString(), provider: 'jev', model: 'fixture-jev', requestedModel: 'fixture-jev', caseHash: 'a'.repeat(64), round: 1, warmup: false, cancelled: false, ok: true, pass: true, ms: 10, ...extra });
test('lanes run serially but fast lane finishes all tasks before slow lane first result', async () => {
  let release; const gate = new Promise(r => { release = r; });
  const inFlight = { fast: 0, slow: 0 }, order = [];
  const jobs = ['fast', 'slow'].map(id => ({ id, run: async ({ round }) => {
    assert.equal(++inFlight[id], 1);
    if (id === 'slow' && round === 1) await gate;
    inFlight[id]--; return { ok: true, ms: 1 };
  } }));
  const running = independentRun({ rounds: 3, jobs, onRecord: r => { order.push(r.lane); if (order.length === 3) release(); } });
  const records = await running;
  assert.deepEqual(order.slice(0, 3), ['fast', 'fast', 'fast']); assert.equal(records.length, 6);
});
test('stop prevents future tasks without dropping already started results; warmup excluded from return', async () => {
  const controller = new AbortController(); const observed = [];
  const records = await independentRun({ rounds: 10, warmup: 1, signal: controller.signal, jobs: ['jev','deepseek'].map(id => ({ id, run: async () => ({ ok: false, ms: 2 }) })), onRecord: r => { observed.push(r); controller.abort(); } });
  assert.equal(observed.length, 2); assert.ok(observed.every(r => r.warmup)); assert.equal(records.length, 0);
});
test('JEV original response whitespace is retained verbatim, independently of parsed validation', async () => {
  const request = optimizedRequest();
  const raw = { model: 'fixture', answers: Object.fromEntries(Object.entries(request.questions).map(([id,q]) => [id,q.type==='noul'?{type:'noul',noul:expectedOptimized[id]?.99:.01}:{type:'choice',choice:expectedOptimized[id],confidence:1,probabilities:Object.fromEntries(Object.keys(q.criteria).map(k=>[k,k===expectedOptimized[id]?1:0]))}])) };
  const wire = '  '+JSON.stringify(raw)+'\n'; const progress=[];
  const result=await callProvider({ provider:'jev',request,body:request,key:'fixture',fetchImpl:async()=>new Response(wire),onProgress:r=>progress.push(r.rawText) });
  assert.equal(result.ok,true); assert.equal(result.rawText,wire); assert.ok(progress.includes(wire));
});
test('aggregate includes all increments, model groups, errors, missing labels and cancellation accurately', () => {
  const records=[sample('1'), sample('2',{ok:false,pass:false,ms:999}), sample('3',{ok:true,pass:null,ms:30}), sample('4',{warmup:true}),sample('5',{cancelled:true,ok:false,pass:false}),sample('6',{provider:'deepseek',model:'fixture-ds',ms:100})];
  const g=aggregateHistory(records).find(g=>g.provider==='jev');
  assert.equal(g.attempts,3);assert.equal(g.graded,2);assert.equal(g.accuracy,50);assert.equal(g.p50,10);assert.equal(g.p95,30);assert.equal(g.failed,1);assert.equal(g.cancelled,1);assert.equal(g.warmup,1);
  const aliases = aggregateHistory([sample('alias-ok',{requestedModel:'alias',model:'version-1'}), sample('alias-fail',{requestedModel:'alias',model:'alias',ok:false,pass:false})]);
  assert.equal(aliases.length,1); assert.equal(aliases[0].accuracy,50);
  assert.equal(aggregateHistory(records).length,2);assert.deepEqual(aggregateHistory(records,'b'.repeat(64)),[]);
  assert.equal(historyRecord({...sample('safe'),Authorization:'secret',raw:'secret',request:'secret'}).Authorization,undefined);
});
test('append history is durable, idempotent, concurrent-safe and never replaces corrupt original data', async t => {
  const root=await mkdtemp(join(tmpdir(),'jev-history-test-'));t.after(()=>rm(root,{recursive:true,force:true}));const path=join(root,'private','history.jsonl'),store=historyStore(path);
  await Promise.all([store.append(sample('1')),store.append(sample('2')),store.append(sample('1'))]);
  assert.equal((await historyStore(path).read()).length,2);assert.equal((await stat(path)).mode&0o777,0o600);
  assert.equal((await readFile(path,'utf8')).trim().split('\n').length,2);
  await writeFile(path,'corrupt-line\n');await assert.rejects(store.append(sample('3')));assert.equal(await readFile(path,'utf8'),'corrupt-line\n');
});
test('history API persists increments across server restarts and rejects cross-origin writes', async t => {
  const root=await mkdtemp(join(tmpdir(),'jev-history-api-'));t.after(()=>rm(root,{recursive:true,force:true}));let server,base;
  const start=async()=>{server=createPlaygroundServer({credentialsPath:join(root,'private','credentials.json')});server.listen(0,'127.0.0.1');await once(server,'listening');base=`http://127.0.0.1:${server.address().port}`};
  const stop=()=>new Promise(r=>{server.close(r);server.closeAllConnections()});await start();t.after(stop);
  const post=(record,origin=base)=>fetch(base+'/api/history',{method:'POST',headers:{Origin:origin,'Content-Type':'application/json'},body:JSON.stringify(record)});
  assert.equal((await post(sample('1'),'https://foreign.example')).status,403);
  assert.equal((await post(sample('1'))).status,200);await stop();await start();
  assert.equal((await post(sample('2'))).status,200);assert.equal((await post(sample('1'))).status,200);
  const data=await(await fetch(base+'/api/history')).json();assert.equal(data.records.length,2);
  assert.equal((await fetch(base+'/playground/history.jsonl')).status,404);
});
