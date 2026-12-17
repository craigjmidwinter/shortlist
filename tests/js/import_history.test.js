'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const calls = [];
const over_cap = ['fit-answers.json', 'standing-answers.md'].map((file, i) => ({
  file, detail: i + 1, question: 'Example ' + i, text: 'x'.repeat(320) + '\n' + i, reason: 'over cap'
}));
const routes = {};
const JK = {
  lib: require('../../web/lib.js'), main: {}, unplaced: () => [],
  route(name, fn) { routes[name] = fn; },
  show(...nodes) { JK.screen = nodes; },
  button(text, attrs, onclick) { return JK.el('button', { text, ...attrs, onclick }); },
  state: { list: {}, review: { unplaced: [], over_cap: [] } }, loadPostings() {},
  // the over-cap answers are kept in the data folder; this stands in for /api/review-lists
  async loadReview() { calls.push({ method: 'GET', url: '/api/review-lists' }); JK.state.review.over_cap = over_cap.map(({ detail, ...x }) => x); },
  saveReview(kind, items) { calls.push({ method: 'PUT', url: '/api/review-lists', body: { [kind]: items } }); JK.state.review[kind] = items; },
  el(tag, attrs, children = []) {
    return { tag, attrs, children, addEventListener() {}, querySelectorAll: () => [], querySelector: () => null, appendChild(child) { children.push(child); } };
  },
  async api(method, url, body) {
    // the profile screen's "What was added" list (core/answer_bullets.py): not part of this flow, so not counted
    if (url === '/api/answer-bullets') return { ok: true, body: { added: [], waiting: [], notice: '', places: [] } };
    // and its "Build your knowledge base" panel (core/kb_questions.py), closed until opened
    if (url === '/api/kb/questions') return { ok: true, body: { open: false, question: null, declined: [], places: [] } };
    calls.push({ method, url, body });
    return { ok: true, body: { token: 'preview', over_cap, counts: { new: 13 }, groups: {}, statuses: {}, details: ['Line 20', 'Fit over cap', 'Standing over cap'], backup: 'backup' } };
  }
};
const code = fs.readFileSync(path.join(__dirname, '../../web/sources.js'), 'utf8');
const window = { JK, location: {} };
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../web/profile.js'), 'utf8'), { window });
function descendants(nodes) {
  return nodes.filter(n => n && n.tag).flatMap(n => [n, ...descendants(n.children)]);
}
vm.runInNewContext(code.replace("JK.route('sources', sourcesScreen);", 'JK.historyImport = historyImport;'), { window });
(async function () {
  const [, label, preview, output, capList] = JK.historyImport().children;
  assert.strictEqual(capList.children.length, 0);
  const text = fs.readFileSync(path.join(__dirname, '../fixtures/import-history/pipeline.md'), 'utf8');
  label.children[1].files = [{ name: 'pipeline.md', text: async () => text }];
  await preview.attrs.onclick();
  assert.strictEqual(calls.length, 1);
  assert.strictEqual(calls[0].url, '/api/import-history/preview');
  assert.strictEqual(calls[0].body.files['pipeline.md'], text);
  const edits = descendants(output.children).filter(n => n.attrs.text === 'Edit');
  assert.strictEqual(edits.length, 2);
  JK.state.list = { loaded: true, rows: [] };
  JK.state.profile = { answers: [], contact: {}, roles: [], stories: [], skills: [], education: [], preferences: {} };
  edits.forEach((edit, i) => {
    window.location.hash = '#/sources';
    edit.attrs.onclick();
    assert.strictEqual(window.location.hash, '#/profile');
    routes.profile();
    const section = descendants(JK.screen).find(n => n.attrs.id === 'sec-answers');
    const fields = descendants([section]).filter(n => ['input', 'textarea'].includes(n.tag));
    assert.deepStrictEqual(fields.map(n => n.value), [over_cap[i].question, over_cap[i].text]);
    assert(JK.dirty());
    assert.strictEqual(JK.state.profile.answers.length, 0);
    assert.strictEqual(calls.length, 1);
  });
  await output.children.at(-1).attrs.onclick();
  assert.strictEqual(calls[1].method, 'POST');
  assert.strictEqual(calls[1].url, '/api/import-history/apply');
  assert.strictEqual(calls[1].body.token, 'preview');
  assert.match(output.textContent, /backup/);
  // after the apply, the over-cap answers are listed from the data folder, so a reload keeps them
  assert.strictEqual(calls[3].url, '/api/review-lists');
  const keptEdits = descendants(capList.children).filter(n => n.attrs.text === 'Edit');
  assert.strictEqual(keptEdits.length, 2);
  keptEdits[0].attrs.onclick();
  assert.strictEqual(calls[4].method, 'PUT');
  assert.deepStrictEqual(calls[4].body.over_cap.map(x => x.question), [over_cap[1].question]);
})().catch(e => { console.error(e); process.exit(1); });
