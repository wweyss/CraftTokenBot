// Standalone browser tests. No production network, no real Telegram or paid calls.
const {test, expect} = require('@playwright/test');
const fs = require('node:fs');
const path = require('node:path');
const html = fs.readFileSync(path.resolve(__dirname, '../../index.html'), 'utf8');
const ORIGIN = 'https://miniapp.qa.invalid';
const catalog = [['primary',1,0],['claude',9,0],['flux',5,0],['veo',400,0],['edit_speed',18,0],['edit_quality',44,0]];
const profile = {v:2,id:7,name:'QA',username:'qa',paid_credits:1000,bonus_credits:5,balance:1005,pk:[['p1',100,50]],c:catalog};

async function boot(page, options={}) {
  const events={requests:[],pageErrors:[],blocked:[]};
  page.on('pageerror', e=>events.pageErrors.push(e.message));
  await page.addInitScript(({platform,auth})=>{
    window.__qa={sent:[],opened:[],closed:0};
    window.Telegram={WebApp:{
      platform,initData:auth,initDataUnsafe:{user:{id:7,first_name:'QA'}},
      ready(){},expand(){},isVersionAtLeast(){return false},
      sendData(s){window.__qa.sent.push(JSON.parse(s))},
      openLink(u){window.__qa.opened.push(u)},close(){window.__qa.closed++}
    }};
  },{platform:options.platform||'tdesktop',auth:options.guest?'':'fake-init-data'});
  // Intercept ALL requests. Never send test traffic to actual services.
  await page.route('**/*',async route=>{
    const req=route.request(),u=new URL(req.url());
    if(u.origin!==ORIGIN){
      if(u.hostname==='telegram.org' && req.resourceType()==='script')
        return route.fulfill({contentType:'application/javascript',body:'// Telegram SDK replaced by QA mock'});
      events.blocked.push(u.origin);
      return route.abort();
    }
    if(u.pathname==='/miniapp')return route.fulfill({contentType:'text/html; charset=utf-8',body:html});
    if(u.pathname==='/api/miniapp/catalog')return route.fulfill({json:{ok:true,c:catalog}});
    if(u.pathname==='/api/miniapp/profile')return route.fulfill(options.guest?{status:401,json:{ok:false,error:'Not authenticated'}}:{json:{ok:true,profile}});
    if(u.pathname==='/api/miniapp/generate'){
      events.requests.push({body:req.postData()||'',method:req.method()});
      if(options.failFirst && events.requests.length===1)return route.abort('failed');
      if(options.denied)return route.fulfill({status:402,json:{ok:false,error:'Недостаточно монеток'}});
      return route.fulfill({status:202,json:{ok:true}});
    }
    return route.fulfill({status:404,body:''});
  });
  await page.goto(ORIGIN+'/miniapp');
  await expect(page.locator('#no-profile')).toBeHidden();
  if(!options.guest)await expect(page.locator('#big-balance')).toContainText('1005');
  return events;
}
const nav = (page,view)=>page.locator('.bottom [data-view="'+view+'"]').click();
const tab = (page,tool)=>page.locator('#studio-tabs [data-tool="'+tool+'"]').click();
const field = (body,key)=>new RegExp('name="'+key+'"\\r?\\n\\r?\\n([^\\r\\n]*)').exec(body)?.[1];
async function imageRequest(page,prompt='QA cat'){
  await nav(page,'studio');await tab(page,'image');
  await page.locator('#prompt').fill(prompt);
  await page.locator('#gen-go').click();
}
test('navigation, catalog search, draft, profile and topup',async({page})=>{
  const events=await boot(page);
  await nav(page,'models');
  await page.locator('#model-search').fill('Claude');
  await expect(page.locator('#model-list .model')).toHaveCount(1);
  await page.locator('#model-list .model').click();
  await expect(page.locator('#studio-chat')).toBeVisible();
  await tab(page,'image');
  await page.locator('#prompt').fill('QA draft');
  await page.locator('#save-draft').click();
  await expect(page.locator('#draft-list')).toContainText('QA draft');
  await page.locator('#draft-list [data-draft="0"]').click();
  await expect(page.locator('#prompt')).toHaveValue('QA draft');
  await nav(page,'profile');
  await expect(page.locator('#big-balance')).toContainText('1005');
  await page.locator('#view-profile [data-view="topup"]').click();
  await expect(page.locator('#package-list [data-package="p1"]')).toBeVisible();
  await page.locator('#package-list [data-package="p1"]').click();
  await expect(page.locator('#pay-package')).toBeEnabled();
  expect(events.requests).toHaveLength(0);
  expect(events.pageErrors).toEqual([]);
});
test('photo upload limits and valid edit submission',async({page})=>{
  const events=await boot(page);
  await nav(page,'studio');await tab(page,'edit');
  await page.locator('#edit-go').click();
  await expect(page.locator('#edit-error')).toBeVisible();
  const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a0uUAAAAASUVORK5CYII=','base64');
  await page.locator('#edit-files').setInputFiles(['a','b','c'].map(n=>({name:n+'.png',mimeType:'image/png',buffer:png})));
  await expect(page.locator('#edit-previews .thumb')).toHaveCount(2);
  await page.locator('#edit-go').click();
  await expect.poll(()=>events.requests.length).toBe(1);
  expect(field(events.requests[0].body,'action')).toBe('photo_edit');
  expect(events.pageErrors).toEqual([]);
});
test('insufficient funds displays backend error, no silent success',async({page})=>{
  const events=await boot(page,{denied:true});
  await imageRequest(page);
  await expect(page.locator('#toast')).toContainText('Недостаточно монеток');
  await expect(page.locator('#gen-go')).toBeEnabled();
  expect(events.requests).toHaveLength(1);
});
test('guest cannot submit a paid request',async({page})=>{
  const events=await boot(page,{guest:true,platform:'unknown'});
  await imageRequest(page);
  await expect(page.locator('#toast')).toBeVisible();
  expect(events.requests).toHaveLength(0);
  expect(await page.evaluate(()=>window.__qa.sent.length)).toBe(0);
});
test('QA-03 retry keeps the original ID after uncertain outcome',async({page})=>{
  const events=await boot(page,{failFirst:true});
  await imageRequest(page);
  await expect(page.locator('#toast')).toContainText('Нет связи');
  await expect(page.locator('#gen-go')).toBeEnabled();
  await page.locator('#gen-go').click();
  await expect.poll(()=>events.requests.length).toBe(2);
  expect(field(events.requests[0].body,'request_id')).toBeTruthy();
  expect(field(events.requests[1].body,'request_id')).toBe(field(events.requests[0].body,'request_id'));
});
for(const size of [{width:320,height:568},{width:390,height:844},{width:768,height:1024},{width:1280,height:800}]){
  test('layout '+size.width+'x'+size.height,async({page})=>{
    await page.setViewportSize(size);
    const events=await boot(page);
    for(const view of ['home','models','studio','history','profile']){
      await nav(page,view);
      await expect(page.locator('#view-'+view)).toBeVisible();
      const overflow=await page.evaluate(()=>({width:innerWidth,scrollWidth:document.documentElement.scrollWidth,offenders:[...document.querySelectorAll('body *')].filter(e=>{const r=e.getBoundingClientRect();return r.width>0&&r.right>innerWidth+1&&getComputedStyle(e).position!=='fixed'}).slice(0,12).map(e=>({tag:e.tagName,id:e.id,cls:typeof e.className==='string'?e.className:'',right:Math.round(e.getBoundingClientRect().right)}))}));
      expect(overflow.scrollWidth,view+' '+JSON.stringify(overflow)).toBeLessThanOrEqual(overflow.width+1);
    }
    await nav(page,'studio');await tab(page,'image');
    await expect(page.locator('#gen-go')).toBeVisible();
    await expect(page.locator('#gen-go')).toBeInViewport();
    expect(events.pageErrors).toEqual([]);
  });
}
