/** Teaching-only vectors and weights; no vendor inference or measured probabilities. */
export const OPTIONS = [
  {key:'docs',label:'文档修订',code:'A',description:'说明过时、示例或链接需要修改'},
  {key:'bug',label:'产品缺陷',code:'B',description:'产品实际行为异常，需要修复'},
  {key:'support',label:'使用咨询',code:'C',description:'使用方法或配置方面的疑问'},
  {key:'other',label:'其他',code:'D',description:'上述范围之外的请求'}
];
export const WEIGHTS = [[2.6,-1.5,0.2],[0.4,2.4,0.1],[1.0,-0.4,0.4],[-0.2,0.2,0.1]];
export const dot=(a,b)=>a.reduce((s,v,i)=>s+v*b[i],0);
export function softmax(values,T=1){
  if(!values.length||!Number.isFinite(T)||T<=0)throw new Error('positive temperature and nonempty logits required');
  const top=Math.max(...values),e=values.map(v=>Math.exp((v-top)/T)),sum=e.reduce((a,b)=>a+b,0);
  return e.map(v=>v/sum);
}
export const argmax=a=>a.indexOf(Math.max(...a));
export function model({evidence=0.15,temperature=1,extra=false,joint=true}={}){
  const h=[1,evidence,0.5];
  const options=OPTIONS.slice(0,extra?4:3);
  const logits=WEIGHTS.slice(0,options.length).map(w=>dot(w,h));
  const probability=softmax(logits,temperature);
  // Vocabulary has six explicitly represented tokens in this tiny teaching model.
  const vocab=[...logits.slice(0,3),-0.4,0.1,-0.8];
  const vocabProbability=softmax(vocab,temperature);
  const mass=vocabProbability.slice(0,3).reduce((a,b)=>a+b,0);
  // The candidate markers hold context-dependent representations. A shared w reads all of them.
  const markers=logits.map((s,i)=>[s-0.2*(i+1),i+1]);
  const shared=[1,0.2];
  // Tiny single-head field interaction. Q=K=V=F, residual F'=F+lambda*Attention(F).
  const fields=[[0.2,1.5*evidence],[0.9,0.3],[0.8,0.15]];
  const attention=fields.map(q=>softmax(fields.map(k=>dot(q,k)/Math.sqrt(2))));
  const mixed=fields.map((f,i)=>f.map((v,k)=>v+(joint?0.8:0)*attention[i].reduce((s,a,j)=>s+a*fields[j][k],0)));
  const fieldLogits=[logits.slice(0,3).map((s,i)=>s+(i===1?0.4:-0.1)*(mixed[0][1]-fields[0][1])),[mixed[1][0],2*mixed[1][1]],[mixed[2][0],2.4*mixed[2][1]]];
  const fieldProbabilities=fieldLogits.map(s=>softmax(s,temperature));
  return {h,options,logits,probability,winner:argmax(probability),vocab,vocabProbability,mass,markers,shared,fields,attention,mixed,fieldLogits,fieldProbabilities};
}
