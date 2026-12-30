// 资源只能通过父窗口请求数据。宿主同时注入 CSP 并校验 frame 的消息源。
export function html(uri: string) {
  const board = uri === "ui://compass-dashboard/viewer";
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>
*{box-sizing:border-box}body{font:14px/1.6 system-ui;color:#142e3c;background:white;margin:12px}body.dark{background:#17252d;color:#fafafa}
section{display:flex;flex-wrap:wrap;gap:8px}label{display:grid;gap:4px;flex:1}select,button{font:inherit;color:inherit;background:transparent;border:1px solid #728694;border-radius:8px;padding:8px;min-height:44px;cursor:pointer}option{color:#142e3c}button{width:100%;text-align:left;margin:4px 0;overflow-wrap:anywhere}button b{display:block;height:8px;border-radius:6px;background:#21817c}#sync{background:#086459;color:white;text-align:center}h3,p{margin:8px 0}#rows{max-height:270px;overflow:auto}#msg{overflow-wrap:anywhere}</style></head>
<body><h3>${board ? "经营看板" : "经营指标探索"}</h3><section ${board ? 'style="display:none"' : ""}>
<label>指标<select id="metric"><option value="margin">毛利率</option><option value="revenue">成交额</option></select></label>
<label>大区<select id="region"><option value="east">华东</option><option value="north">华北</option><option value="south">华南</option></select></label>
<label>渠道<select id="channel"><option value="all">全部</option><option value="online">线上</option><option value="store">门店</option></select></label>
<label>时间窗<select id="days"><option value="7">7 天</option><option value="30">30 天</option><option value="90">90 天</option></select></label></section>
<p role="status" id="msg">正在加载…</p><div id="rows"></div><button id="sync" disabled>同步当前结论到对话</button>
<script>
const el=id=>document.getElementById(id),board=${board},msg=el('msg'),rows=el('rows'),sync=el('sync')
let seq=0,last='',args={}
function send(method,params){parent.postMessage({jsonrpc:'2.0',id:++seq,method,params},'*')}
function resize(){parent.postMessage({jsonrpc:'2.0',method:'ui/notifications/size-changed',params:{height:document.body.offsetHeight+32}},'*')}
new ResizeObserver(resize).observe(document.body)
function load(key){
 sync.disabled=true;msg.textContent='正在查询…';rows.replaceChildren()
 args=board?(key?{dashboard_id:key}:{}):{metric:el('metric').value,region:el('region').value,channel:el('channel').value,days:Number(el('days').value),dimension:key||'channel'}
 send('tools/call',{name:board?(key?'get_dashboard_spec':'list_dashboards'):'drilldown_metric_anomaly',arguments:args})
}
document.querySelectorAll('select').forEach(x=>x.onchange=()=>load())
sync.onclick=()=>send('context/update',{text:last})
addEventListener('message',e=>{
 if(e.source!==parent||e.data?.jsonrpc!=='2.0'||e.data.id!==seq)return
 const r=e.data.result
 if(e.data.error){msg.textContent=e.data.error.message;sync.disabled=true;return}
 if(r?.initialized){if(r.theme==='dark')document.body.classList.add('dark');for(const k of ['region','channel','days','metric'])if(r.initialArgs?.[k])el(k).value=r.initialArgs[k];load();return}
 if(r?.synced){msg.textContent='结论已同步到对话';return}
 const data=r?.data||{},items=data.rows||data.items||data.cards||[]
 last=data.summary||data.title||('共 '+items.length+' 个看板');msg.textContent=last
 const max=Math.max(1,...items.map(v=>Math.abs(Number(v.value??v.summary?.value??0))))
 for(const item of items){const btn=document.createElement('button'),val=item.value??item.summary?.value
 btn.textContent=(item.title||item.label)+'  '+(val===undefined?'查看':val+(data.unit||''))
 const bar=document.createElement('b');bar.style.width=Math.max(1,100*Math.abs(Number(val||0))/max)+'%';btn.append(bar)
 btn.onclick=()=>load(board?item.id:item.label);rows.append(btn)}
 sync.disabled=false
})
send('ui/initialize',{})
</script></body></html>`;
}
