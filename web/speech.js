/* Browser speech for Interview prep practice, on this computer only. No DOM building, no network.
   Loaded by the page as window.JKSpeech and by tests/js/speech.test.js through require(), with stubs.

   The rule: no audio leaves the computer.
   - Speech to text: some browsers send the microphone audio to an online recognition service by default. So
     recognition is used ONLY when the browser says, through feature detection, that it can recognise the language
     on this device (SpeechRecognition.available({langs, processLocally: true}) === 'available', or the older
     availableOnDevice(lang) === 'available'), and the recognizer is then switched to on-device only
     (processLocally = true, or mode = 'ondevice-only') and checked to have taken it. Anything else means typed
     answers only, with the reason shown. No language pack is installed from here.
   - Text to speech: ONLY a voice whose localService is exactly true, set on every utterance. A network voice is
     never used, and with no local voice nothing is spoken.
   - Both are off until the person turns them on for a prep session (defaultPrefs); typed answers are the default. */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.JKSpeech = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  const NO_RECOGNITION = 'This browser has no speech recognition, so answers are typed.';
  const NOT_ON_DEVICE = 'This browser would send your voice to an online service to turn it into text, so answers are typed. ' +
    'Voice answers work only where the browser can recognise speech on this computer.';
  const NEEDS_PACK = 'This browser can recognise speech on this computer once its on-device language pack is installed ' +
    '(in the browser\'s own settings). Until then, answers are typed.';
  const NO_VOICE = 'This computer has no on-device voice for this language, so questions are shown, not read aloud. ' +
    'Online voices are never used.';
  const NO_SYNTH = 'This browser cannot read text aloud, so questions are shown, not read aloud.';

  function defaultPrefs() { return { speak: false, listen: false }; }

  function lower(s) { return String(s == null ? '' : s).toLowerCase(); }

  /** The voices that run on this computer: localService must be exactly true. */
  function localVoices(synth) {
    if (!synth || typeof synth.getVoices !== 'function') return [];
    let all;
    try { all = synth.getVoices(); } catch (e) { return []; }
    return Array.prototype.filter.call(all || [], function (v) { return !!v && v.localService === true; });
  }

  /** The best local voice for lang (exact, then same language, then the default local one), else null. */
  function pickVoice(synth, lang) {
    const vs = localVoices(synth), want = lower(lang), base = want.split('-')[0];
    return vs.find(function (v) { return lower(v.lang) === want; }) ||
      vs.find(function (v) { return lower(v.lang).split('-')[0] === base; }) ||
      vs.find(function (v) { return v.default === true; }) || null;
  }

  /** {ok, voice, reason}: whether questions can be read aloud with a local voice. */
  function voiceSupport(win, lang) {
    const synth = win && win.speechSynthesis;
    if (!synth || typeof win.SpeechSynthesisUtterance !== 'function') return { ok: false, voice: null, reason: NO_SYNTH };
    const voice = pickVoice(synth, lang);
    return voice ? { ok: true, voice: voice, reason: '' } : { ok: false, voice: null, reason: NO_VOICE };
  }

  /** Reads text aloud with a local voice. Returns false, having spoken nothing, when no local voice is there. */
  function speak(win, text, lang) {
    const s = voiceSupport(win, lang);
    if (!s.ok || !text) return false;
    const u = new win.SpeechSynthesisUtterance(String(text));
    u.voice = s.voice;
    if (u.voice !== s.voice || !u.voice || u.voice.localService !== true) return false;
    u.lang = s.voice.lang || lang;
    try { win.speechSynthesis.cancel(); } catch (e) { /* nothing was playing */ }
    win.speechSynthesis.speak(u);
    return true;
  }

  function stopSpeaking(win) {
    try { if (win && win.speechSynthesis) win.speechSynthesis.cancel(); } catch (e) { /* nothing was playing */ }
  }

  function recognitionClass(win) {
    return (win && (win.SpeechRecognition || win.webkitSpeechRecognition)) || null;
  }

  function verdict(status, how) {
    if (status === 'available') return { ok: true, how: how, reason: '' };
    if (status === 'downloadable' || status === 'downloading') return { ok: false, how: '', reason: NEEDS_PACK };
    return { ok: false, how: '', reason: NOT_ON_DEVICE };
  }

  /** Promise of {ok, how, reason}: whether answers may be spoken, i.e. recognised on this device. Never constructs
      a recognizer and never installs anything. */
  async function listenSupport(win, lang) {
    const SR = recognitionClass(win);
    if (!SR) return { ok: false, how: '', reason: NO_RECOGNITION };
    const proto = SR.prototype || {};
    try {
      if (typeof SR.available === 'function' && 'processLocally' in proto) {
        return verdict(await SR.available({ langs: [lang], processLocally: true }), 'processLocally');
      }
      if (typeof SR.availableOnDevice === 'function' && 'mode' in proto) {
        return verdict(await SR.availableOnDevice(lang), 'ondevice-only');
      }
    } catch (e) {
      return { ok: false, how: '', reason: NOT_ON_DEVICE };
    }
    return { ok: false, how: '', reason: NOT_ON_DEVICE };
  }

  /** A recognizer switched to on-device only, or null. Only with a support result that said ok. */
  function makeRecognizer(win, lang, support) {
    if (!support || support.ok !== true || (support.how !== 'processLocally' && support.how !== 'ondevice-only')) return null;
    const SR = recognitionClass(win);
    if (!SR) return null;
    const r = new SR();
    if (support.how === 'processLocally') {
      r.processLocally = true;
      if (r.processLocally !== true) return null;
    } else if (support.how === 'ondevice-only') {
      r.mode = 'ondevice-only';
      if (r.mode !== 'ondevice-only') return null;
    } else {
      return null;
    }
    r.lang = lang;
    r.continuous = true;
    r.interimResults = true;
    r.maxAlternatives = 1;
    return r;
  }

  /** The words heard so far, from a recognition result event: {final, interim}. */
  function transcript(event) {
    let fin = '', interim = '';
    const res = (event && event.results) || [];
    for (let i = 0; i < res.length; i++) {
      const alt = res[i] && res[i][0];
      if (!alt || typeof alt.transcript !== 'string') continue;
      if (res[i].isFinal) fin += alt.transcript; else interim += alt.transcript;
    }
    return { final: fin.replace(/\s+/g, ' ').trim(), interim: interim.replace(/\s+/g, ' ').trim() };
  }

  return { defaultPrefs: defaultPrefs, localVoices: localVoices, pickVoice: pickVoice, voiceSupport: voiceSupport,
    speak: speak, stopSpeaking: stopSpeaking, listenSupport: listenSupport, makeRecognizer: makeRecognizer,
    transcript: transcript,
    REASONS: { NO_RECOGNITION: NO_RECOGNITION, NOT_ON_DEVICE: NOT_ON_DEVICE, NEEDS_PACK: NEEDS_PACK, NO_VOICE: NO_VOICE, NO_SYNTH: NO_SYNTH } };
});
