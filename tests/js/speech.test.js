/* Tests for web/speech.js with stub browsers. Run by tests/ui_logic_test.py with node; no packages.
   The rule under test: no audio leaves the computer (on-device recognition only, local voices only, off by default). */
'use strict';
const assert = require('assert');
const path = require('path');
const S = require(path.join(__dirname, '..', '..', 'web', 'speech.js'));

const tests = [];
function test(name, fn) { tests.push([name, fn]); }

// ---- stubs ------------------------------------------------------------------

function synthWith(voices) {
  const spoken = [];
  return { spoken: spoken, cancelled: 0, getVoices: function () { return voices; },
    speak: function (u) { spoken.push(u); }, cancel: function () { this.cancelled++; } };
}
function Utterance(text) { this.text = text; this.voice = null; this.lang = ''; }
const NET = { name: 'Online voice', lang: 'en-US', localService: false, default: true };
const NET2 = { name: 'Unknown voice', lang: 'en-US' };   // localService missing: not local
const LOCAL = { name: 'Device voice', lang: 'en-US', localService: true };
const LOCAL_UK = { name: 'Device voice UK', lang: 'en-GB', localService: true };

// A recognizer class. opts: available (static result or a function), legacy (availableOnDevice), sticks (whether
// processLocally / mode keep the value set), none (no on-device API at all).
function recognizerClass(opts) {
  opts = opts || {};
  const made = [], calls = [];
  function SR() { made.push(this); this._local = false; this._mode = ''; }
  if (!opts.none && !opts.legacy) {
    Object.defineProperty(SR.prototype, 'processLocally', {
      get: function () { return this._local; },
      set: function (v) { if (opts.sticks !== false) this._local = v; }, configurable: true });
    SR.available = async function (o) {
      calls.push(o);
      if (opts.throws) throw new Error('no');
      return opts.available;
    };
  }
  if (opts.legacy) {
    Object.defineProperty(SR.prototype, 'mode', {
      get: function () { return this._mode; },
      set: function (v) { if (opts.sticks !== false) this._mode = v; }, configurable: true });
    SR.availableOnDevice = async function (lang) { calls.push(lang); return opts.available; };
  }
  SR.made = made;
  SR.calls = calls;
  return SR;
}

// ---- off by default -----------------------------------------------------------

test('speech is off until the person opts in', function () {
  assert.deepStrictEqual(S.defaultPrefs(), { speak: false, listen: false });
  S.defaultPrefs().speak = true;                              // a fresh object each time
  assert.deepStrictEqual(S.defaultPrefs(), { speak: false, listen: false });
});

// ---- text to speech: local voices only ----------------------------------------

test('only voices with localService === true count as local', function () {
  const synth = synthWith([NET, NET2, LOCAL, { lang: 'en-US', localService: 'true' }, null]);
  assert.deepStrictEqual(S.localVoices(synth), [LOCAL]);
  assert.deepStrictEqual(S.localVoices(null), []);
  assert.deepStrictEqual(S.localVoices({ getVoices: function () { throw new Error('x'); } }), []);
});

test('with only network voices nothing is spoken and the reason is given', function () {
  const synth = synthWith([NET, NET2]);
  const win = { speechSynthesis: synth, SpeechSynthesisUtterance: Utterance };
  const v = S.voiceSupport(win, 'en-US');
  assert.strictEqual(v.ok, false);
  assert.strictEqual(v.reason, S.REASONS.NO_VOICE);
  assert.strictEqual(S.speak(win, 'How would you design a rate limiter?', 'en-US'), false);
  assert.strictEqual(synth.spoken.length, 0);
});

test('a local voice is set on the utterance explicitly, never the default network one', function () {
  const synth = synthWith([NET, LOCAL_UK, LOCAL]);
  const win = { speechSynthesis: synth, SpeechSynthesisUtterance: Utterance };
  assert.strictEqual(S.speak(win, 'Tell me about a time you handled an outage.', 'en-US'), true);
  assert.strictEqual(synth.spoken.length, 1);
  assert.strictEqual(synth.spoken[0].voice, LOCAL);
  assert.strictEqual(synth.spoken[0].voice.localService, true);
  assert.strictEqual(synth.spoken[0].text, 'Tell me about a time you handled an outage.');
  // same language, other region: still a local voice
  const win2 = { speechSynthesis: synthWith([NET, LOCAL_UK]), SpeechSynthesisUtterance: Utterance };
  assert.strictEqual(S.speak(win2, 'Hello', 'en-US'), true);
  assert.strictEqual(win2.speechSynthesis.spoken[0].voice, LOCAL_UK);
});

test('an utterance that refuses the voice is not spoken', function () {
  function Stubborn(text) { this.text = text; Object.defineProperty(this, 'voice', { get: function () { return NET; }, set: function () {} }); }
  const synth = synthWith([LOCAL]);
  assert.strictEqual(S.speak({ speechSynthesis: synth, SpeechSynthesisUtterance: Stubborn }, 'Hi', 'en-US'), false);
  assert.strictEqual(synth.spoken.length, 0);
});

test('a browser without speech synthesis reads nothing aloud', function () {
  assert.strictEqual(S.voiceSupport({}, 'en-US').reason, S.REASONS.NO_SYNTH);
  assert.strictEqual(S.speak({}, 'Hi', 'en-US'), false);
});

// ---- speech to text: on-device only -------------------------------------------

test('no recognition at all: typed only', async function () {
  const s = await S.listenSupport({}, 'en-US');
  assert.deepStrictEqual([s.ok, s.reason], [false, S.REASONS.NO_RECOGNITION]);
  assert.strictEqual(S.makeRecognizer({}, 'en-US', s), null);
});

test('recognition that cannot promise on-device (the network default) is never constructed', async function () {
  const SR = recognizerClass({ none: true });
  const win = { webkitSpeechRecognition: SR };
  const s = await S.listenSupport(win, 'en-US');
  assert.deepStrictEqual([s.ok, s.reason], [false, S.REASONS.NOT_ON_DEVICE]);
  assert.strictEqual(S.makeRecognizer(win, 'en-US', s), null);
  assert.strictEqual(S.makeRecognizer(win, 'en-US', { ok: true, how: 'network' }), null);
  assert.strictEqual(SR.made.length, 0);
});

test('on-device available: asked with processLocally, and the recognizer is switched to it', async function () {
  const SR = recognizerClass({ available: 'available' });
  const win = { SpeechRecognition: SR };
  const s = await S.listenSupport(win, 'en-US');
  assert.deepStrictEqual(SR.calls, [{ langs: ['en-US'], processLocally: true }]);
  assert.deepStrictEqual([s.ok, s.how], [true, 'processLocally']);
  assert.strictEqual(SR.made.length, 0);                     // detecting constructs nothing
  const r = S.makeRecognizer(win, 'en-US', s);
  assert.ok(r);
  assert.strictEqual(r.processLocally, true);
  assert.strictEqual(r.lang, 'en-US');
});

test('a language pack still to download, unavailable, or a failing check: typed only', async function () {
  for (const status of ['downloadable', 'downloading']) {
    const s = await S.listenSupport({ SpeechRecognition: recognizerClass({ available: status }) }, 'en-US');
    assert.deepStrictEqual([s.ok, s.reason], [false, S.REASONS.NEEDS_PACK], status);
  }
  const u = await S.listenSupport({ SpeechRecognition: recognizerClass({ available: 'unavailable' }) }, 'en-US');
  assert.deepStrictEqual([u.ok, u.reason], [false, S.REASONS.NOT_ON_DEVICE]);
  const t = await S.listenSupport({ SpeechRecognition: recognizerClass({ throws: true }) }, 'en-US');
  assert.strictEqual(t.ok, false);
});

test('a recognizer that does not keep processLocally = true is dropped', async function () {
  const SR = recognizerClass({ available: 'available', sticks: false });
  const win = { SpeechRecognition: SR };
  const s = await S.listenSupport(win, 'en-US');
  assert.strictEqual(s.ok, true);
  assert.strictEqual(S.makeRecognizer(win, 'en-US', s), null);
});

test('the older on-device API: availableOnDevice and mode = ondevice-only', async function () {
  const SR = recognizerClass({ legacy: true, available: 'available' });
  const win = { webkitSpeechRecognition: SR };
  const s = await S.listenSupport(win, 'en-GB');
  assert.deepStrictEqual(SR.calls, ['en-GB']);
  assert.deepStrictEqual([s.ok, s.how], [true, 'ondevice-only']);
  assert.strictEqual(S.makeRecognizer(win, 'en-GB', s).mode, 'ondevice-only');
  const bad = recognizerClass({ legacy: true, available: 'available', sticks: false });
  assert.strictEqual(S.makeRecognizer({ webkitSpeechRecognition: bad }, 'en-GB', s), null);
});

test('transcript joins final and interim words', function () {
  const ev = { results: [Object.assign([{ transcript: ' Start from  the limits ' }], { isFinal: true }),
    Object.assign([{ transcript: 'a token' }], { isFinal: false })] };
  assert.deepStrictEqual(S.transcript(ev), { final: 'Start from the limits', interim: 'a token' });
  assert.deepStrictEqual(S.transcript({}), { final: '', interim: '' });
});

(async function () {
  let passed = 0;
  for (const [name, fn] of tests) {
    try { await fn(); passed++; } catch (e) { console.log('FAIL ' + name + '\n' + (e && e.stack)); }
  }
  console.log(passed + ' of ' + tests.length + ' passed');
  process.exit(passed === tests.length ? 0 : 1);
})();
