'use strict';
const assert = require('assert').strict;
global.window = { JKLib: require('../../web/lib.js'), addEventListener() {} };
global.document = { getElementById() {}, querySelector() {}, addEventListener() {} };
global.location = { hash: '' };
global.File = class {
  constructor(bytes) { this.size = bytes.length; this.arrayBuffer = async () => bytes; }
};
let calls = 0, content, options;
global.fetch = async (url, opts) => {
  calls++;
  options = opts;
  const chunks = content.slice();
  const reader = { read: async () => chunks.length ? { value: chunks.shift() } : { done: true } };
  return { ok: true, body: { getReader: () => reader } };
};
require('../../web/app.js');

async function run() {
  const read = window.JK.readTemplate;
  const bytes = new TextEncoder().encode('{}');
  assert.equal(await read(new File(bytes)), '{}');
  await assert.rejects(read(new File(new Uint8Array(16385))));
  for (const url of ['http://example.com/demo.json', 'https://user@example.com/demo.json',
    'https://example.com/demo.json?key=x', 'data:text/plain,{}', 'file:///demo.json', 'https://127.0.0.1/demo.json']) {
    await assert.rejects(read(url));
  }
  assert.equal(calls, 0);
  const url = 'https://example.com/demo.json';
  content = [bytes.slice(0, 1), bytes.slice(1)];
  assert.equal(await read(url), '{}');
  assert.equal(options.headers, undefined);
  assert.equal(options.credentials, 'omit');
  assert.equal(options.redirect, 'error');
  assert.equal(options.referrerPolicy, 'no-referrer');
  content = [new Uint8Array(16384), bytes];
  await assert.rejects(read(url), /16 KiB/);
  assert.ok(options.signal.aborted);
}
run().catch(e => { console.error(e); process.exitCode = 1; });
