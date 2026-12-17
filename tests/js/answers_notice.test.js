'use strict';
// The "N answers can become bullets" notice (core/answer_bullets.py) links to a route the hash router knows: the
// Profile screen, opened at the list of answers that can become bullets, which gets the focus. Synthetic data only.
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const L = require('../../web/lib.js');
const routes = {};
const focused = [];
const VIEW = { added: [], notice: '2 answers can become bullets', places: [{ id: 'role-1', label: 'Engineer at Example Corp' }],
  waiting: [{ id: 'ans-1', text: 'Ran 4 clusters at Example Corp in 2022.', state: 'complete', target: 'role-1' },
    { id: 'ans-2', text: 'Wrote 3 runbooks at Sample Labs in 2019.', state: 'partial', target: '' }] };
const JK = {
  lib: L, main: {}, unplaced: () => [],
  route(name, fn) { routes[name] = fn; },
  show(...nodes) { JK.screen = nodes; },
  button(text, attrs, onclick) { return JK.el('button', { text, ...attrs, onclick }); },
  makeBullet(a) { return JK.el('div', { 'class': 'make-bullet', 'data-answer': a.id }); },
  state: { list: { loaded: true, rows: [] }, review: { unplaced: [], over_cap: [] },
    profile: { answers: [], contact: {}, roles: [], stories: [], skills: [], education: [], preferences: {} } },
  loadPostings() {}, loadReview() {}, saveReview() {}, announce() {}, action() {},
  el(tag, attrs, children = []) {
    const n = { tag, attrs: attrs || {}, children, addEventListener() {}, querySelectorAll: () => [], querySelector: () => null,
      appendChild(child) { children.push(child); }, scrollIntoView() {}, focus() { focused.push(n); }, classList: { add() {}, remove() {} } };
    Object.defineProperty(n, 'textContent', { get: () => '', set: v => { if (v === '') children.length = 0; } });
    return n;
  },
  async api(method, url) {
    if (url === '/api/answer-bullets') return { ok: true, body: VIEW };
    return { ok: true, body: {} };
  }
};
const window = { JK, location: {} };
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../web/profile.js'), 'utf8'), { window, document: { getElementById: () => null } });
function descendants(nodes) {
  return nodes.filter(n => n && n.tag).flatMap(n => [n, ...descendants(n.children)]);
}
const tick = () => new Promise(r => setTimeout(r, 0));

(async function () {
  routes.profile();
  await tick();
  const notice = descendants(JK.screen).find(n => n.attrs.id === 'answers-notice');
  assert(notice, 'the notice is shown');
  const link = notice.children[0];
  assert.strictEqual(link.attrs.text, '2 answers can become bullets');
  // the router reads the link as a known route, never the New screen
  const to = L.parseHash(link.attrs.href);
  assert.strictEqual(to.name, 'profile');
  assert.notStrictEqual(to.name, 'new');
  assert(routes[to.name], 'the link names a registered route');
  // following it opens Profile at the answers list, which takes the focus
  focused.length = 0;
  routes[to.name](to.arg);
  await tick();
  const head = descendants(JK.screen).find(n => n.attrs.id === to.arg);
  assert(head, 'the answers list is on the screen the link opens');
  assert.strictEqual(head.attrs.id, 'answers-waiting');
  assert.deepStrictEqual(focused, [head]);
  const list = descendants(JK.screen).find(n => n.attrs.id === 'waiting-list');
  assert.deepStrictEqual(list.children.map(li => li.attrs['data-answer']), ['ans-1', 'ans-2']);
  // opened plainly, Profile does not move the focus to it
  focused.length = 0;
  routes.profile();
  await tick();
  assert.deepStrictEqual(focused, []);
  console.log('answers notice: ok');
})().catch(e => { console.error(e); process.exit(1); });
