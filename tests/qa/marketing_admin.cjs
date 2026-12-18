/* Standalone opt-in marketing tab smoke test. No production network, billing,
 * browser auth or shared application globals. Run with node; Playwright optional
 * dependency is already used by the existing Mini App QA. */
'use strict';
const assert=require('node:assert/strict');
const path=require('node:path');
const fs=require('node:fs');
const mod=require('../../marketing/admin.js');
assert.equal(mod.parseRubles('123,45'),12345);
assert.equal(mod.parseRubles('0'),0);
assert.equal(mod.parseRubles(''),null);
assert.throws(()=>mod.parseRubles('1.234'));
assert.throws(()=>mod.parseRubles('1e3'));
assert.equal(mod.parseCount('0'),0);
assert.equal(mod.parseCount(''),null);
assert.throws(()=>mod.parseCount('-1'));
assert.equal(mod.knownSum([{a:0},{a:null}],'a'),null);
assert.equal(mod.knownSum([{a:0},{a:2}],'a'),2);
assert.deepEqual(mod.sortRows([{n:null},{n:2},{n:10}], 'n','number',true).map(x=>x.n),[10,2,null]);

if(process.argv.includes('--unit-only')) {
  console.log('Marketing admin helpers OK');
  process.exit(0);
}
const {chromium}=require('playwright');
(async()=>{
  const opt={headless:true,args:['--no-sandbox']};
  if(process.env.CHROMIUM_PATH)opt.executablePath=process.env.CHROMIUM_PATH;
  const browser=await chromium.launch(opt);
  try{
    const page=await browser.newPage({viewport:{width:1200,height:900}});
    const errors=[];
    page.on('pageerror',err=>errors.push(err.message));
    await page.route('**/*',route=>route.abort());
    await page.setContent('<!doctype html><html lang="ru"><body><main class="admbody" id="panel"></main></body></html>');
    const admin=fs.readFileSync(path.resolve(__dirname,'../../admin_panel.js'),'utf8');
    // Reuse the actual admin CSS; evaluate no application script.
    const style=admin.match(/__st\.textContent=('(?:[^'\\]|\\.)*');document\.head/)[1];
    await page.addStyleTag({content:require('node:vm').runInNewContext(style)});
    await page.addStyleTag({content:':root{--bg:#0b0d10;--panel:#151518;--line:#26262a;--text:#f4efe9;--muted:#a39a90;--copper:#ff923f;--copper2:#ffb87f}*{box-sizing:border-box}body{margin:12px;background:var(--bg);color:var(--text);font:14px system-ui}input,select,textarea,button{max-width:100%;font:inherit}.card{padding:10px;border:1px solid var(--line);border-radius:14px}.btn{cursor:pointer;padding:7px}.admbody{min-width:0}'});
    await page.addScriptTag({path:path.resolve(__dirname,'../../marketing/admin.js')});
    await page.evaluate(async()=>{
      window.calls=[];window.copies=[];window.downloads=[];
      const campaign={id:'11111111-1111-4111-8111-111111111111',name:'<img src=x onerror=alert(1)>'};
      const links={web:'https://gptstudioai.ru/r/test/web',bot:'https://gptstudioai.ru/r/test/bot',miniapp:'https://gptstudioai.ru/r/test/miniapp'};
      const placement={id:'22222222-2222-4222-8222-222222222222',campaign_id:campaign.id,campaign_name:campaign.name,platform_name:'Канал MAX',utm_source:'max',utm_medium:'paid_post',spend_kopecks:0,actual_views:100,version:1,links};
      window.campaigns=[campaign];window.placements=[placement];
      const call=async(url,method,raw)=>{
        const data=raw===undefined?null:JSON.parse(raw);
        calls.push({url,method,data});
        if(url.endsWith('/campaigns')){
          if(method==='POST'){const c={id:'33333333-3333-4333-8333-333333333333',name:data.name};campaigns.push(c);return {ok:true,campaign:c};}
          return {ok:true,campaigns};
        }
        if(url.includes('/performance'))return window.blocked
          ? {ok:false,status:503,error:'Сбор полной статистики ещё не подключён'}
          : {ok:true,as_of:'2026-12-18T12:00:00Z',placements:[{...placement,new_registrations:0,cac_rub:null},{...placement,platform_name:'Канал TG',new_registrations:10,cac_rub:'12.5'}]};
        if(url.includes('/placements')){
          if(method==='POST'){const p={...data,id:'44444444-4444-4444-8444-444444444444',version:1,links};placements.push(p);return {ok:true,placement:p};}
          if(method==='PUT'){Object.assign(placement,data,{version:2});return {ok:true,placement};}
          return {ok:true,placements};
        }
        throw Error('Unexpected request');
      };
      await GPTStudioMarketing.mount(document.getElementById('panel'),{
        adminCall:call,copy:async v=>copies.push(v),download:v=>downloads.push(v)
      }).ready;
    });
    assert.equal(await page.locator('img').count(),0);
    assert.ok(await page.getByText('Канал MAX',{exact:true}).count());
    assert.ok(await page.getByText('Нет данных',{exact:true}).count());
    await page.getByRole('button',{name:'Копировать Web',exact:true}).first().click();
    assert.deepEqual(await page.evaluate(()=>copies),['https://gptstudioai.ru/r/test/web']);
    await page.locator('[name=campaign_name]').fill('Новая кампания');
    await page.getByRole('button',{name:'Создать кампанию',exact:true}).click();
    await page.waitForFunction(()=>document.querySelector('[name=campaign_id]').value==='33333333-3333-4333-8333-333333333333');
    await page.locator('[name=platform_name]').fill('Тест размещения');
    await page.locator('[name=utm_source]').fill('telegram');
    await page.locator('[name=spend_kopecks]').fill('100,25');
    await page.locator('[name=actual_views]').fill('0');
    await page.getByRole('button',{name:'Создать размещение',exact:true}).click();
    await page.waitForFunction(()=>calls.some(c=>c.method==='POST'&&c.url.endsWith('/placements')));
    let data=await page.evaluate(()=>calls.find(c=>c.method==='POST'&&c.url.endsWith('/placements')).data);
    assert.equal(data.spend_kopecks,10025);
    assert.equal(data.actual_views,0);
    assert.equal(data.planned_views,null);
    await page.getByRole('button',{name:'Редактировать',exact:true}).first().click();
    assert.equal(await page.locator('[name=utm_source]').isDisabled(),true);
    await page.locator('[name=actual_views]').fill('42');
    await page.getByRole('button',{name:'Сохранить',exact:true}).click();
    await page.waitForFunction(()=>calls.some(c=>c.method==='PUT'));
    data=await page.evaluate(()=>calls.find(c=>c.method==='PUT').data);
    assert.equal(data.version,1);
    assert.equal(data.actual_views,42);
    await page.locator('[name=source]').fill('max');
    await page.getByRole('button',{name:'Показать отчёт',exact:true}).click();
    await page.waitForFunction(()=>calls.some(c=>c.url.includes('/performance?source=max')));
    await page.getByRole('button',{name:'Скачать CSV',exact:true}).click();
    assert.deepEqual(await page.evaluate(()=>downloads),['/api/admin/marketing/performance.csv?source=max']);
    await page.setViewportSize({width:390,height:844});
    const layout=await page.evaluate(()=>({viewport:innerWidth,documentWidth:document.documentElement.scrollWidth,
      scrollable:document.querySelector('.admtt').scrollWidth>document.querySelector('.admtt').clientWidth}));
    assert.ok(layout.documentWidth<=layout.viewport,JSON.stringify(layout));
    assert.equal(layout.scrollable,true);
    await page.evaluate(()=>{window.blocked=true;});
    await page.getByRole('button',{name:'Показать отчёт',exact:true}).click();
    await page.waitForFunction(()=>document.body.textContent.includes('Сбор полной статистики ещё не подключён'));
    assert.equal(await page.getByRole('button',{name:'Скачать CSV',exact:true}).isDisabled(),true);
    assert.equal(await page.locator('table').count(),0);
    assert.deepEqual(errors,[]);
    console.log('Marketing admin UI: forms, copies, filters, CSV, unavailable state and mobile overflow OK');
  } finally {await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
