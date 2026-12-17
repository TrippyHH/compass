import test from 'node:test';
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { providerLookup, relayFailure } from './network.mjs';
import { createPlaygroundServer } from './server.mjs';
import { callProvider } from './core.mjs';
import { optimizedRequest } from './scenarios.mjs';

const runLookup = (lookup,host,options) => new Promise((resolve,reject) => lookup(host,options,(error,address,family)=>error?reject(error):resolve({address,family})));
test('provider DNS bypasses stalled OS lookup and preserves both address families',async()=>{
 const lookup=providerLookup({makeResolver:()=>({resolve4:async()=>['192.0.2.1'],resolve6:async()=>['2001:db8::1']}),fallback:()=>assert.fail('OS resolver should not run')});
 assert.deepEqual((await runLookup(lookup,'api.typesafe.ai',{all:true})).address,[{address:'192.0.2.1',family:4},{address:'2001:db8::1',family:6}]);
 assert.deepEqual(await runLookup(lookup,'api.deepseek.com',{family:4}),{address:'192.0.2.1',family:4});
});
test('one DNS family may fail; OS fallback still handles direct-DNS failures and other hosts',async()=>{
 const lookup=providerLookup({makeResolver:()=>({resolve4:async()=>{throw Error('no A')},resolve6:async()=>['2001:db8::2']}),fallback:(host,opts,cb)=>cb(null,'127.0.0.1',4)});
 assert.deepEqual(await runLookup(lookup,'api.typesafe.ai',{}),{address:'2001:db8::2',family:6});
 assert.deepEqual(await runLookup(lookup,'api.typesafe.ai',{family:4}),{address:'127.0.0.1',family:4});
 assert.deepEqual(await runLookup(lookup,'localhost',{}),{address:'127.0.0.1',family:4});
});
test('relay distinguishes DNS, connect timeout and unavailable without exposing exception text',async t=>{
 for(const [cause,code,status] of [['ENOTFOUND','UPSTREAM_DNS_FAILED',502],['UND_ERR_CONNECT_TIMEOUT','UPSTREAM_TIMEOUT',504],['ECONNRESET','UPSTREAM_UNAVAILABLE',502]]){
  const error=new TypeError('private upstream exception',{cause:Object.assign(new Error('secret'),{code:cause})});
  assert.equal(relayFailure(error,'jev',false).status,status);
  const server=createPlaygroundServer({fetchImpl:async()=>{throw error}});server.listen(0,'127.0.0.1');await once(server,'listening');
  t.after(()=>{server.close();server.closeAllConnections()});const base=`http://127.0.0.1:${server.address().port}`;
  const res=await fetch(base+'/api/jev',{method:'POST',headers:{Origin:base,Authorization:'Bearer test-key','Content-Type':'application/json'},body:'{}'});const body=await res.json();
  assert.equal(res.status,status);assert.equal(body.code,code);assert.ok(!JSON.stringify(body).includes('secret'));
  const result=await callProvider({provider:'jev',request:optimizedRequest(),body:optimizedRequest(),proxy:true,fetchImpl:async()=>Response.json(body,{status})});
  assert.match(result.error,cause==='ENOTFOUND'?/域名解析失败/:cause==='UND_ERR_CONNECT_TIMEOUT'?/连接超时/:/暂时无法连接/);
 }
});
