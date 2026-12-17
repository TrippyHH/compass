import test from 'node:test';
import assert from 'node:assert/strict';
import {model} from './model.mjs';
import {requestFor,responseFor,lessonFrame} from './content.mjs';

test('five mechanisms keep one common request; adding a candidate changes only category',()=>{
 const state={evidence:.15,extra:false,joint:true};
 const base=requestFor(state,0);
 for(let mode=1;mode<5;mode++)assert.deepEqual(requestFor(state,mode),base);
 const expanded=requestFor({...state,extra:true},3);
 assert.equal(expanded.questions.category.other,'其他');
 delete expanded.questions.category.other;
 assert.deepEqual(expanded,base);
});

test('both tickets carry their own input through every route and resolve to a valid business key',()=>{
 for(const evidence of [.15,.95])for(let mode=0;mode<5;mode++){
 const state={evidence,extra:mode===3,joint:true},m=model(state),req=requestFor(state,mode);
 const first=lessonFrame(mode,0,state,m),last=lessonFrame(mode,4,state,m);
 assert.ok(JSON.stringify(first.data).includes(req.state.ticket));
 assert.deepEqual(last.data,responseFor(mode,m));
 for(const [field,result] of Object.entries(last.data.answers)){
 assert.ok(result.value in req.questions[field]);
 if(result.probabilities)assert.deepEqual(Object.keys(result.probabilities),Object.keys(req.questions[field]));
 }
 for(let step=0;step<5;step++){
 const f=lessonFrame(mode,step,state,m);
 for(const key of ['actor','from','explain','label','next'])assert.ok(f[key].length>0);
 assert.ok(f.data);
 }
 }
});

test('text route hands its emitted letter to the same mapping and does not invent probabilities',()=>{
 for(const evidence of [.15,.95]){
 const state={evidence},m=model(state),text=lessonFrame(0,2,state,m).data;
 const lookup=lessonFrame(0,3,state,m).data;
 assert.equal(text,lookup.received_text);
 assert.equal(lookup.answer_map[text],lookup.resolved_value);
 assert.equal(lookup.resolved_value,responseFor(0,m).answers.category.value);
 assert.equal(responseFor(0,m).answers.category.probabilities,undefined);
 }
});

test('joint route exposes all fields and exchange changes its actual responses',()=>{
 const on={evidence:.95,joint:true},off={...on,joint:false};
 const a=responseFor(4,model(on)),b=responseFor(4,model(off));
 assert.deepEqual(Object.keys(a.answers),['category','priority','escalate']);
 assert.notDeepEqual(a,b);
 assert.equal(lessonFrame(4,2,off,model(off)).data.exchange,'关闭');
});
