import test from 'node:test';
import assert from 'node:assert/strict';
import {model,softmax,dot,argmax} from './model.mjs';
const close=(a,b)=>assert.ok(Math.abs(a-b)<1e-10,`${a} ≠ ${b}`);
test('candidate renormalization equals selected full-vocabulary probabilities / their mass',()=>{
 for(const temperature of [.4,1,2])for(const evidence of [.15,.95]){const m=model({temperature,evidence});m.probability.forEach((p,i)=>close(p,m.vocabProbability[i]/m.mass));close(m.probability.reduce((a,b)=>a+b,0),1);}
});
test('softmax stable, shift invariant, and positive temperatures preserve argmax',()=>{
 const x=[10000,9999,9997];close(softmax(x)[0],softmax(x.map(v=>v-10000))[0]);
 for(const t of [.01,.4,1,100])assert.equal(argmax(softmax(x,t)),0);
 assert.throws(()=>softmax(x,0));
});
test('new candidate changes normalization without changing the existing teaching logits',()=>{
 const a=model(),b=model({extra:true});assert.deepEqual(a.logits,b.logits.slice(0,3));b.probability.slice(0,3).forEach((p,i)=>assert.ok(p<a.probability[i]));
});
test('shared scorer computes each candidate logit, including newly added candidate',()=>{
 for(const e of [.15,.95]){const m=model({evidence:e,extra:true});m.markers.forEach((h,i)=>close(dot(h,m.shared),m.logits[i]));}
});
test('joint attention rows normalize; zero coupling is identity; outputs normalize per field',()=>{
 const independent=model({evidence:.95,joint:false}),joint=model({evidence:.95,joint:true});
 assert.deepEqual(independent.fields,independent.mixed);
 joint.attention.forEach(row=>close(row.reduce((a,b)=>a+b,0),1));
 joint.fieldProbabilities.forEach(row=>close(row.reduce((a,b)=>a+b,0),1));
 assert.notDeepEqual(independent.fieldProbabilities,joint.fieldProbabilities);
 assert.equal(joint.fieldProbabilities.length,3);assert.deepEqual(joint.fieldProbabilities.map(a=>a.length),[3,2,2]);
});
test('the two cases produce different category decisions',()=>{assert.equal(model({evidence:.15}).winner,0);assert.equal(model({evidence:.95}).winner,1);});
