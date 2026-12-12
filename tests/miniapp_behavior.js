// Behavioural tests for the Mini App script (node tests/miniapp_behavior.js). Runs index.html's <script> in a vm with a DOM stub.
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const html = fs.readFileSync(process.argv[2] || 'index.html', 'utf8');
const script = html.slice(html.indexOf('<script>') + 8, html.lastIndexOf('</script>'));

// Initial text / hidden state of every element with an id, taken from the real markup (the page relies on them: balance dash, hidden notices).
const initial = {};
for (const m of html.slice(0, html.indexOf('<script>')).matchAll(/<(\w+)([^>]*?)\bid="([^"]+)"([^>]*)>([^<]*)/g)) {
  initial[m[3]] = {hidden: /(^|\s)hidden(\s|=|$)/.test(m[2] + ' ' + m[4]), text: m[5].replace(/&amp;/g, '&').trim()};
}

function load({search = '', initData = 'init', platform = 'tdesktop'} = {}) {
  const els = {};
  const mk = id => {
    const init = initial[id] || {hidden: false, text: ''};
    const e = {textContent: init.text, hidden: init.hidden, value: '', disabled: false, placeholder: '', dataset: {}, style: {}, children: [], attrs: {}, handlers: {},
      classList: {add() {}, remove() {}, toggle() {}, contains: () => false},
      append(...a) { this.children.push(...a) }, replaceChildren(...a) { this.children = a }, setAttribute(k, v) { this.attrs[k] = v },
      removeAttribute(k) { delete this.attrs[k] }, addEventListener(t, f) { this.handlers[t] = f }, focus() {}, dispatchEvent() {}, closest: () => null,
      querySelector: () => null, remove() {}};
    return e;
  };
  const sent = [];
  const sandbox = {
    console, TextEncoder, TextDecoder, URLSearchParams, atob, Event, setTimeout, clearTimeout, Date, JSON, Uint8Array, Math, Number, Object, Array, String, Set, RegExp, Error,
    document: {getElementById: id => els[id] || (els[id] = mk(id)), createElement: () => mk(), createElementNS: () => mk(), querySelectorAll: () => [], addEventListener() {}},
    location: {search},
    crypto: {getRandomValues: a => a.fill(7)},
  };
  const winHandlers = {};
  sandbox.window = sandbox; sandbox.scrollTo = () => {}; sandbox.addEventListener = (t, f) => { winHandlers[t] = f };
  sandbox.Telegram = {WebApp: {platform, initData, initDataUnsafe: {}, sendData: b => sent.push(b), ready() {}, expand() {}, close() {}, isVersionAtLeast: () => false}};
  const ctx = vm.createContext(sandbox);
  vm.runInContext(script, ctx);
  return {ctx, els, sent, winHandlers, run: code => vm.runInContext(code, ctx)};
}
const b64 = o => Buffer.from(JSON.stringify(o)).toString('base64url');
const profile = c => ({v: 2, id: 7, name: 'Иван', username: 'ivan', paid_credits: 100, bonus_credits: 5, pk: [['p1', 100, 50]], c});
let n = 0;
const test = (name, fn) => { fn(); n++; console.log('ok -', name) };

test('no payload: static catalog is unconfirmed, nothing purchasable, instruction shown, no fake balance', () => {
  const t = load();
  t.run('applyProfile()');
  assert.ok(t.run('models.length') > 0);
  assert.strictEqual(t.run('catalogConfirmed'), false);
  assert.ok(t.run('models.every(m=>m.status==="Доступность уточняется"&&m.unconfirmed&&!ready(m)&&m.price===null)'));
  assert.strictEqual(t.els['no-profile'].hidden, false);
  assert.ok(/\/start/.test(t.els['no-profile'].textContent));
  assert.strictEqual(t.ctx.document.getElementById('big-balance').textContent, '—');
  assert.strictEqual(t.run('priceLabel(models[0])'), 'Цена уточняется в боте');
});

test('no payload: every paid sendData path is blocked', () => {
  const t = load();
  t.run('applyProfile()');
  t.els['prompt'].value = 'cat'; t.els['text-prompt'].value = 'hi'; t.els['assist-model'].value = 'primary';
  t.run('sendGenerate();sendEnhance();sendText()');
  assert.strictEqual(t.run("send({action:'generate',type:'photo',model:'primary',prompt:'x'},{rid:true})"), false);
  assert.strictEqual(t.run("send({action:'enhance_prompt',target_model:'primary',text_model:'primary',idea:'x'},{rid:true})"), false);
  assert.strictEqual(t.sent.length, 0);
});

test('empty catalog array in payload also falls back', () => {
  const t = load({search: '?data=' + b64(profile([]))});
  t.run('applyProfile()');
  assert.strictEqual(t.run('catalogConfirmed'), false);
  assert.ok(t.run('models.every(m=>!ready(m))'));
});

test('confirmed payload keeps real statuses and allows paid send for ready models only', () => {
  const t = load({search: '?data=' + b64(profile([['primary', 2, 0], ['gemini', 3, 1], ['claude', 4, 2]]))});
  t.run('applyProfile()');
  assert.strictEqual(t.run('catalogConfirmed'), true);
  assert.strictEqual(t.els['no-profile'].hidden, true);
  const st = JSON.parse(t.run('JSON.stringify(models.map(m=>[m.slot,m.status]))'));
  assert.deepStrictEqual(st.filter(([k]) => ['primary', 'gemini', 'claude'].includes(k)).sort(), [['claude', 'Недоступна'], ['gemini', 'Скоро'], ['primary', 'Подключено']].sort());
  assert.strictEqual(t.run("send({action:'text_request',model:'primary',prompt:'hi'},{rid:true})"), true);
  assert.strictEqual(t.sent.length, 1);
  assert.strictEqual(t.run("send({action:'text_request',model:'gemini',prompt:'hi'},{rid:true})"), false);
  assert.strictEqual(t.run("send({action:'text_request',model:'nope',prompt:'hi'},{rid:true})"), false);
  assert.strictEqual(t.sent.length, 1);
  assert.strictEqual(t.els['big-balance'].textContent.includes('105'), true);
});

test('sendData size limit still enforced', () => {
  const t = load({search: '?data=' + b64(profile([['primary', 2, 0]]))});
  t.run('applyProfile()');
  assert.strictEqual(t.run("send({action:'text_request',model:'primary',prompt:'я'.repeat(3000)},{rid:true})"), false);
});
console.log(n + ' JS tests passed');
