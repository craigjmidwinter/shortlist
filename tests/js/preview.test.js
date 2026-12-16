'use strict';
const assert = require('node:assert/strict');
const calls = [];
let now = 0, id = 0;
const timers = new Map();
global.setTimeout = (fn, ms) => { timers.set(++id, {fn, due: now + ms}); return id; };
global.clearTimeout = key => timers.delete(key);
function advance(ms) {
  now += ms;
  for (const [key, timer] of timers) if (timer.due <= now) { timers.delete(key); timer.fn(); }
}
function el(tag, attrs = {}, kids = []) {
  return Object.assign({tag, children: kids.filter(Boolean), style: {}, clientWidth: 800,
    get firstChild() { return this.children[0]; },
    appendChild(n) { this.children.push(n); },
    append(...nodes) { this.children.push(...nodes); },
    replaceChildren(...nodes) { this.children = nodes; },
    insertBefore(n) { this.children.unshift(n); },
    setAttribute(k,v) { this[k] = v; }, removeAttribute(k) { delete this[k]; }
  }, attrs);
}
global.ResizeObserver = class { observe() {} disconnect() {} };
global.document = {createTextNode: text => el('text', {text})};
global.window = {JK: {el, state: {}, route() {}, button: (text, attrs, onclick) => el('button', {...attrs, text, onclick}),
  api: (method, url, body) => new Promise(resolve => calls.push({body, resolve}))}};
require('../../web/pick.js');
function all(n) { return [n, ...(n.children || []).flatMap(all)]; }
const tick = () => new Promise(resolve => setImmediate(resolve));
(async () => {
  const editor = window.JK.resumeEditor();
  const find = tag => all(editor.node).find(n => n.tag === tag);
  const details = find('details');
  details.open = true;
  details.ontoggle();
  const presets = {Classic: {version:1, layout:'single', body:'sans', display:'sans', size:10.2,
    nameSize:21, spacing:'normal', ink:'#000000', accent:'#000000', rules:true, caps:true, markers:true,
    order:['summary','competencies','experience','projects','skills','education'], hidden:[],
    sidebar:['skills','education'], image:'off'}};
  function answer(i, label) {
    const style = calls[i].body.style ? JSON.parse(calls[i].body.style) : presets.Classic;
    calls[i].resolve({ok:true, body:{html:label + style.layout, style, presets, pages:2,
      width:612, height:792, side:39.6, fill:91, covers:['classic','ledger'], cover_layout:'classic'}});
  }
  answer(0,'initial');
  await tick();
  const preview = all(details).find(n => n.class === 'style-preview');
  const live = all(details).find(n => n['aria-live'] === 'polite');
  assert.equal(live.textContent, 'Preview updated, 2 pages');
  assert.equal(find('iframe').sandbox, '');
  assert(find('iframe').title);
  assert.equal(all(details).filter(n => n.role === 'radiogroup').length, 2);
  assert(all(details).some(n => n.text === 'Move up'));
  assert(all(details).some(n => n.text === 'Move down'));
  for (let i = 1; i <= 20; i++) {
    const layout = i % 2 ? 'two-column' : 'single';
    const radio = all(details).find(n => n.name === 'columns' && n.value === layout);
    radio.checked = true;
    radio.onchange();
    assert.equal(JSON.parse(calls[i].body.style).layout, layout);
    assert.deepEqual(JSON.parse(calls[i].body.style).sidebar, presets.Classic.sidebar);
  }
  advance(149);
  assert.equal(preview.children[0].style.opacity, '1');
  advance(1);
  assert.equal(preview.children[0].style.opacity, '0.6');
  assert.match(live.textContent, /Updating preview/);
  assert.match(find('iframe').srcdoc, /initial/);
  answer(20,'latest');
  await tick();
  for (let i = 19; i; i--) answer(i,'stale');
  await tick();
  assert.equal(find('iframe').srcdoc, 'latestsingle');
  assert.equal(preview['aria-busy'], undefined);
  for (const type of ['number','color','text']) {
    const field = all(details).find(n => n.type === type);
    const count = calls.length;
    field.oninput();
    advance(299);
    field.oninput();
    advance(299);
    assert.equal(calls.length, count);
    advance(1);
    assert.equal(calls.length, count + 1);
    calls.at(-1).resolve({ok:false, body:{error:'Render failed'}});
    await tick();
    assert.equal(live.textContent, 'Render failed');
    assert.equal(find('iframe').srcdoc, 'latestsingle');
    all(details).find(n => n.text === 'Retry').onclick();
    answer(calls.length - 1,'latest');
    await tick();
  }
  const save = all(details).find(n => n.text === 'Save design for all jobs');
  save.onclick();
  assert.equal(preview['aria-busy'], 'true');
  assert.equal(calls.at(-1).body.save, true);
  console.log(calls.at(-1).body.style);
  answer(calls.length - 1, 'saved');
  await tick();
  assert.match(live.textContent, /Design saved/);
})().catch(e => { console.error(e); process.exitCode = 1; });
