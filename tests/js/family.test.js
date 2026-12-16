'use strict';
const assert = require('node:assert/strict');
const routes = {};
let panel, saved, reloads = 0;
const state = {profile: {preferences: {role_family: '', seniority_floor: 'senior'}}};
global.document = {addEventListener() {}};
global.window = {JK: {
  state, lib: {clone: structuredClone},
  route(name, fn) { routes[name] = fn; },
  resumeEditor() { return {node: {before(node) { panel = node; }}, open() {}}; },
  el(tag, attrs, children) { return {tag, ...attrs, children}; },
  button(text, attrs, onclick) { return {text, onclick}; },
  show() {},
  loadList() { reloads++; },
  async api(method, path, body) {
    if (method === 'POST' && path === '/api/role-family') return {ok: true, body: {inferred: 'engineering'}};
    assert.equal(method, 'PUT');
    assert.equal(path, '/api/profile');
    saved = body;
    return {ok: true};
  }
}};
require('../../web/profile.js');
(async () => {
  routes.settings();
  await Promise.resolve();
  const [label, save] = panel.children;
  const field = label.children[1];
  assert.equal(label.children[0], 'Target role family');
  assert.match(field.placeholder, /Engineering .*inferred from your profile/);
  assert.equal(field.value, '');
  field.value = 'Sales';
  await save.onclick();
  assert.deepEqual(saved.preferences, {role_family: 'Sales', seniority_floor: 'senior'});
  routes.settings();
  const [again, clear] = panel.children;
  assert.equal(again.children[1].value, 'Sales');
  again.children[1].value = '';
  await clear.onclick();
  assert.equal(saved.preferences.role_family, '');
  assert.equal(reloads, 2);
})().catch(e => { console.error(e); process.exitCode = 1; });
