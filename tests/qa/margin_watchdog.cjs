/* Offline admin component logic test; never mounts the whole application or
 * contacts a live server. Browser/layout QA is separate. */
'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const script=fs.readFileSync(path.resolve(__dirname,'../../admin_panel.js'),'utf8');
const start=script.indexOf('function adminMarginWatchdog(box)'),end=script.indexOf('async function adminFinance(box)',start);
assert.ok(start>0&&end>start);
const source=script.slice(start,end);
assert.ok(!/\bstyle\s*:|\.innerHTML\s*=/.test(source),'No inline CSS or unsafe HTML in the watchdog');
class Element {
  constructor(tag,attrs={},children=[]){
    this.tag=tag;this.attrs=attrs;this.children=children;this.isConnected=true;
    this.classList={toggle:(name,on)=>{
      const classes=new Set((attrs.className||'').split(' ').filter(Boolean));
      if(on)classes.add(name);else classes.delete(name);
      attrs.className=[...classes].join(' ');
    }};
    Object.assign(this,attrs);
  }
  append(...children){this.children.push(...children)}
  replaceChildren(...children){this.children=children}
  setAttribute(name,value){this.attrs[name]=value}
  querySelectorAll(tag){return this.children.flatMap(n=>n instanceof Element?[...(n.tag===tag?[n]:[]),...n.querySelectorAll(tag)]:[])}
  text(){return (this.textContent||'')+this.children.map(n=>n instanceof Element?n.text():String(n)).join(' ')}
}
(async()=>{
  const requests=[],timers=new Map();let tid=0,all=false,fail=false;
  const summary={total_requests:5,credits_charged:100,revenue_rub:10,api_cost_rub:null,
    known_api_cost_rub:6,actual_api_cost_rub:5,estimated_api_cost_rub:1,unknown_cost_count:1,
    estimated_cost_count:1,gross_margin_pct:null,net_margin_pct:null,net_profit_rub:null,anomaly_count:2,
    loss_count:1,low_margin_count:1,missing_cost_count:1,settlement_mismatch_count:0};
  const data={ok:true,summary,to:'2026-12-18T12:00:00Z',usd_rub:100,credit_rub:.1,low_margin_threshold_pct:50,
    rows:[{job_id:'some-job-id',ledger_id:'1',model:'<img onerror=alert(1)>',provider_used:'kie',
      source:'web',observed_at:'2026-12-18T12:00:00Z',credits_charged:10,revenue_rub:1,api_usd:.02,
      api_cost_rub:2,gross_margin_pct:-100,net_margin_pct:-129,net_profit_rub:-1.125,
      api_usd_estimated:false,anomalies:['loss','low_margin']}]};
  const ctx=vm.createContext({el:(tag,attrs,...children)=>new Element(tag,attrs,children),
    document:{hidden:false},setTimeout:fn=>{timers.set(++tid,fn);return tid},clearTimeout:id=>timers.delete(id),
    adminCall:async(url,method)=>{requests.push([url,method]);return fail?{ok:false,error:'Недоступно'}:
      {...data,rows:all?[]:data.rows}},
    Intl,Date,Number,String,Promise});
  vm.runInContext(source+'\nthis.mount=adminMarginWatchdog;',ctx);
  const root=new Element('main');
  const flush=()=>new Promise(resolve=>setImmediate(resolve));
  ctx.mount(root);await flush();
  assert.equal(requests[0][0],'/api/admin/margin-audit?window=1h&only_anomalies=1');
  assert.match(root.text(),/Нет данных/);
  assert.match(root.text(),/Убыток/);
  assert.match(root.text(),/some-job-id/);
  assert.match(root.text(),/<img onerror=alert\(1\)>/);
  assert.equal(root.querySelectorAll('img').length,0);
  assert.equal(root.querySelectorAll('tr').filter(n=>n.className==='admaudit-loss').length,1);
  root.querySelectorAll('button').find(b=>b.textContent==='24 часа').onclick();await flush();
  assert.equal(requests.at(-1)[0],'/api/admin/margin-audit?window=24h&only_anomalies=1');
  all=true;root.querySelectorAll('button').find(b=>b.textContent==='Все последние 50').onclick();await flush();
  assert.equal(requests.at(-1)[0],'/api/admin/margin-audit?window=24h&only_anomalies=0');
  assert.equal(root.querySelectorAll('table').length,0);
  fail=true;root.querySelectorAll('button').find(b=>b.textContent==='Обновить').onclick();await flush();
  assert.match(root.text(),/Недоступно/);
  assert.equal(timers.size,1);
  root.children[0].isConnected=false;
  const before=requests.length;
  for(const fn of [...timers.values()])fn();
  await flush();assert.equal(requests.length,before);
  console.log('Margin watchdog: safe rendering, period/filter, unavailable data, polling cleanup OK');
})().catch(err=>{console.error(err);process.exitCode=1;});
