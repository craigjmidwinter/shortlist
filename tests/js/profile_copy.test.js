'use strict';
// The Profile screen's copy of the profile is read again from the server after every write from its own panels
// (Build your knowledge base, Make this a bullet), so a Save right after one keeps what it saved; a Save from an older
// copy is refused (409) and the screen reloads, keeping the person's unsaved edits, or says it could not; a
// deliberate delete stays deleted. The server here is a stub that keeps a revision like server/app.py. Synthetic data.
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const L = require('../../web/lib.js');
const routes = {};
const confirms = [];
const clone = x => JSON.parse(JSON.stringify(x));
const PROFILE = { schema_version: 1, contact: { name: 'Robin Example', email: 'robin@example.com', phone: '+1 555 0100', location: 'Springfield', links: [] },
  summary: 'Engineer.', roles: [{ id: 'role-1', company: 'Example Corp', title: 'Engineer', location: '', start: '2021', end: '',
    bullets: [{ id: 'role-1-b1', text: 'Cut errors by 30 percent.', flagship: false }] }],
  skills: [], education: [], stories: [], answers: [], preferences: {} };
const server = { profile: clone(PROFILE), rev: 1, puts: [] };
const rev = () => 'r' + server.rev;
const Q = { id: 'role-no-outcome:role-1', kind: 'role-no-outcome', question: 'At Engineer at Example Corp, what did your work lead to?',
  target: 'role-1', state: 'open', follow_up: false, exits: { never: 'I have never done that', enough: "That's all I have" }, would_add: '' };
const PLACES = [{ id: 'role-1', label: 'Engineer at Example Corp' }];
const ANSWER = { id: 'ans-7', question: Q.question, text: 'Kept 3 services up at Example Corp in 2022.', role: 'role-1', requirement: '',
  source: 'you', added: '2026-12-17', state: 'complete', gap: Q.id };

function reply(body, status) { return { ok: !status || status < 400, status: status || 200, body: body, revision: '' }; }
const JK = {
  lib: L, main: {}, unplaced: () => [], setUnplaced() {}, paintShell() {}, loadList() {},
  route(name, fn) { routes[name] = fn; },
  show(...nodes) { JK.screen = nodes; },
  button(text, attrs, onclick) { return JK.el('button', { text, ...attrs, onclick }); },
  makeBullet(a, places, done) { confirms.push(done); return JK.el('div', { 'class': 'make-bullet', 'data-answer': a.id }); },
  state: { list: { loaded: true, rows: [] }, review: { unplaced: [], over_cap: [] }, profile: clone(PROFILE), profileRev: 'r1' },
  loadPostings() {}, loadReview() {}, saveReview() {}, announce() {},
  action(btn, opts) { return Promise.resolve(opts.run()).then(r => { if (r.ok) { if (opts.done) opts.done(r.body); } else if (opts.failed) opts.failed(r.body); }); },
  el(tag, attrs, children = []) {
    const n = { tag, attrs: attrs || {}, children: children.filter(c => c !== null && c !== undefined), listeners: {}, value: '', _text: '',
      addEventListener(t, fn) { (n.listeners[t] = n.listeners[t] || []).push(fn); }, querySelectorAll: () => [], querySelector: () => JK.el('span', { inert: true }),
      appendChild(child) { n.children.push(child); }, scrollIntoView() {}, focus() {}, style: {}, scrollHeight: 0, classList: { add() {}, remove() {} } };
    Object.defineProperty(n, 'textContent', { get: () => n._text, set: v => { if (v === '') n.children.length = 0; n._text = v; } });
    return n;
  },
  async api(method, url, body, signal, extra) {
    if (url === '/api/profile' && method === 'GET') return { ok: true, status: 200, body: clone(server.profile), revision: rev() };
    if (url === '/api/profile' && method === 'PUT') {
      if (!extra || !('X-Profile-Revision' in extra)) { server.puts.push({ missing: true }); return reply({ error: 'This page is out of date, so nothing was saved.', revision_required: true }, 428); }
      const sent = extra['X-Profile-Revision'];
      if (sent !== rev()) { server.puts.push({ refused: true }); return reply({ error: 'Your profile changed since this page loaded it, so nothing was saved.', stale: true, revision: rev() }, 409); }
      server.profile = clone(body); server.rev += 1; server.puts.push({ body: clone(body) });
      return reply({ ok: true, revision: rev() });
    }
    if (url === '/api/kb/questions') {
      if (body.action === 'answer') {
        server.profile.answers.push(clone(ANSWER)); server.rev += 1;
        return reply({ open: true, question: null, left: 4, remaining: 0, saved: clone(ANSWER), make: 'bullet', places: PLACES, declined: [] });
      }
      return reply({ open: true, question: clone(Q), left: 5, remaining: 1, places: PLACES, declined: [] });
    }
    if (url === '/api/answer-bullets') return reply({ added: [], waiting: [], notice: '', places: PLACES });
    if (url === '/api/answer-bullets/project-9-b1/undo') {   // the made line goes; the project keeps the person's 2 lines
      server.undos = (server.undos || 0) + 1; server.rev += 1;
      return reply({ added: [], waiting: [], notice: '', places: PLACES, note: 'The project Shift Board stays: you added 2 other lines to it since.' });
    }
    return reply({});
  }
};
const window = { JK, location: {} };
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../web/profile.js'), 'utf8'), { window, document: { getElementById: () => null } });
function all(nodes) { return nodes.filter(n => n && n.tag).flatMap(n => [n, ...all(n.children)]); }
const find = pred => all(JK.screen).find(pred);
const tick = async (n = 4) => { for (let i = 0; i < n; i++) await new Promise(r => setTimeout(r, 0)); };
const lastPut = () => server.puts[server.puts.length - 1];
function type(node, text) { node.value = text; (node.listeners.input || []).forEach(fn => fn()); }
const summaryBox = () => all(find(n => n.attrs.id === 'sec-summary').children).find(n => n.tag === 'textarea');
const saveNote = () => find(n => n.attrs['class'] === 'savebar').children[2]._text;

(async function () {
  routes.profile();
  await tick();
  // (1) an answer in Build your knowledge base, then a Save at once: the answer is kept
  find(n => n.attrs['class'] === 'kb-text').value = ANSWER.text;
  find(n => n.attrs['class'] === 'primary small kb-save').attrs.onclick();
  await tick();
  assert.strictEqual(JK.state.profileRev, rev(), 'the copy was read again after the answer');
  type(summaryBox(), 'Engineer who keeps services up.');
  find(n => n.attrs.id === 'profile-save').attrs.onclick();
  await tick();
  assert(!lastPut().refused, 'the save was not refused');
  assert.deepStrictEqual(lastPut().body.answers.map(a => a.id), ['ans-7'], 'the save kept the answer');
  assert.strictEqual(server.profile.summary, 'Engineer who keeps services up.');
  assert.strictEqual(all(JK.screen).filter(n => n.attrs.id === 'sec-summary').length, 1, 'the screen is drawn once, not twice');

  // (2) Make this a bullet (the L4 list and the panel share it), then a Save: the bullet is kept
  server.profile.roles[0].bullets.push({ id: 'role-1-b2', text: 'Kept 3 services up.', flagship: false, answer: 'ans-7', added: '2026-12-17' });
  server.rev += 1;
  confirms[confirms.length - 1]({ added: [{ bullet_id: 'role-1-b2', text: 'Kept 3 services up.', entry_id: 'role-1', entry_label: 'Engineer at Example Corp', added: '2026-12-17', answer_id: 'ans-7', answer_text: ANSWER.text, kind: 'bullet' }], waiting: [], notice: '', places: PLACES });
  await tick();
  type(summaryBox(), 'Engineer, reliable services.');
  find(n => n.attrs.id === 'profile-save').attrs.onclick();
  await tick();
  assert(!lastPut().refused);
  assert.deepStrictEqual(lastPut().body.roles[0].bullets.map(b => b.id), ['role-1-b1', 'role-1-b2'], 'the save kept the bullet');

  // (3) a write the screen did not see (another tab), then an edit and a Save: refused, reloaded, the edit kept
  server.profile.answers.push(Object.assign(clone(ANSWER), { id: 'ans-8', text: 'Ran 2 audits in 2020.' }));
  server.rev += 1;
  type(summaryBox(), 'Engineer, edited after the other tab saved.');
  find(n => n.attrs.id === 'profile-save').attrs.onclick();
  await tick(6);
  assert(lastPut().refused, 'the stale save was refused');
  assert.deepStrictEqual(server.profile.answers.map(a => a.id), ['ans-7', 'ans-8'], 'nothing was written over');
  assert.match(saveNote(), /reloaded and your unsaved edits were kept/);
  assert.strictEqual(summaryBox().value, 'Engineer, edited after the other tab saved.');
  find(n => n.attrs.id === 'profile-save').attrs.onclick();
  await tick();
  assert(!lastPut().refused);
  assert.strictEqual(server.profile.summary, 'Engineer, edited after the other tab saved.');
  assert.deepStrictEqual(server.profile.answers.map(a => a.id), ['ans-7', 'ans-8'], 'the other tab\'s answer is kept');

  // (4) both changed the same field: the screen says it could not keep the edits; Discard loads the saved profile
  server.profile.summary = 'Changed in the other tab.'; server.rev += 1;
  type(summaryBox(), 'Changed here too.');
  find(n => n.attrs.id === 'profile-save').attrs.onclick();
  await tick(6);
  assert(lastPut().refused);
  assert.match(saveNote(), /could not be kept/);
  assert.strictEqual(server.profile.summary, 'Changed in the other tab.');
  find(n => n.attrs.id === 'profile-discard').attrs.onclick();
  await tick();
  assert.strictEqual(summaryBox().value, 'Changed in the other tab.');
  assert.strictEqual(JK.state.profileRev, rev());

  // (5) the merge itself: a deliberate delete stays deleted; what the server added is kept; a clash is named
  const base = clone(server.profile);
  const mine = clone(base); mine.roles[0].bullets = mine.roles[0].bullets.filter(b => b.id !== 'role-1-b2'); mine.summary = 'Mine.';
  const theirs = clone(base); theirs.answers.push({ id: 'ans-9', question: 'q', text: 'Wrote 4 guides in 2019.', source: 'you' });
  theirs.roles[0].bullets.push({ id: 'role-1-b3', text: 'Led 2 launches.', flagship: false });
  const m = L.mergeEdits(base, mine, theirs);
  assert.deepStrictEqual(m.conflicts, []);
  assert.deepStrictEqual(m.profile.roles[0].bullets.map(b => b.id), ['role-1-b1', 'role-1-b3'], 'deleted on purpose, still deleted');
  assert.deepStrictEqual(m.profile.answers.map(a => a.id), ['ans-7', 'ans-8', 'ans-9']);
  assert.strictEqual(m.profile.summary, 'Mine.');
  const clash = clone(base); clash.roles[0].bullets = clash.roles[0].bullets.map(b => b.id === 'role-1-b2' ? Object.assign({}, b, { text: 'Edited there.' }) : b);
  assert.deepStrictEqual(L.mergeEdits(base, mine, clash).conflicts, ['roles.role-1.bullets.role-1-b2'], 'deleted here, changed there');
  // (6) undo of a made project the person added lines to: the screen shows the server's note, not only
  // "Bullet removed", and keeps the box shown though nothing made from an answer is left in it
  confirms[confirms.length - 1]({ added: [{ bullet_id: 'project-9-b1', text: 'Built a rota app.', entry_id: 'project-9', entry_label: 'Shift Board', added: '2026-12-17', answer_id: 'ans-7', answer_text: ANSWER.text, kind: 'project' }], waiting: [], notice: '', places: PLACES });
  await tick();
  const box = () => find(n => n.attrs.id === 'what-was-added');
  all([box()]).find(n => n.attrs['class'] === 'small link added-undo').attrs.onclick();
  await tick(6);
  assert.strictEqual(server.undos, 1, 'the undo was sent');
  const note = all([box()]).find(n => n.attrs.id === 'undo-note');
  assert(note, 'the undo note is on screen');
  assert.strictEqual(note.attrs.text, 'Bullet removed. The answer stays. The project Shift Board stays: you added 2 other lines to it since.');
  assert.notStrictEqual(box().hidden, true, 'the box stays shown with the note');
  assert.strictEqual(JK.state.profileRev, rev(), 'the copy was read again after the undo');
  assert(!server.puts.some(x => x.missing), 'every save sent the revision it loaded');
  console.log('profile copy: ok');
})().catch(e => { console.error(e); process.exit(1); });
