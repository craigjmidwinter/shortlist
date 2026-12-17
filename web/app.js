/* The page core: helpers, the local API calls, the shell (sidebar, routes, keys), first run, the provider
   screen and the applications, modules and mail screens. Other screens live in their own files and register
   with JK.route(). No build step, no packages. */
(function () {
  'use strict';
  const L = window.JKLib;
  const app = document.getElementById('app');
  const side = document.getElementById('side');
  const MAX = 10 * 1024 * 1024;
  const ACTION_TIMEOUT = 15000;
  const JK = window.JK = { lib: L, state: { profile: null, provider: null, list: null, ui: {} }, keys: null, cleanup: null, dirty: null };
  const state = JK.state;

  function el(tag, attrs, kids) {
    const n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === 'text') n.textContent = attrs[k];
      else if (k.indexOf('on') === 0) n.addEventListener(k.slice(2), attrs[k]);
      else n.setAttribute(k, attrs[k]);
    });
    (kids || []).forEach(function (c) { if (c) n.appendChild(typeof c === 'string' ? document.createTextNode(c) : c); });
    return n;
  }
  function show() {
    app.textContent = '';
    Array.prototype.forEach.call(arguments, function (c) { if (c) app.appendChild(c); });
  }
  function field(label, value, multiline) {
    const input = multiline ? el('textarea', { rows: '3' }) : el('input', { type: 'text' });
    input.value = value || '';
    return { input: input, node: el('label', { 'class': 'field' }, [el('span', { text: label }), input]) };
  }

  function toBase64(buf) {
    let s = '';
    const a = new Uint8Array(buf);
    for (let i = 0; i < a.length; i += 0x8000) s += String.fromCharCode.apply(null, a.subarray(i, i + 0x8000));
    return btoa(s);
  }

  // Small things this browser remembers for the page: the saved filter set, the last visit, the last list.
  const store = {
    get: function (key, fallback) {
      try { const v = localStorage.getItem(key); return v === null ? fallback : JSON.parse(v); } catch (e) { return fallback; }
    },
    set: function (key, value) {
      try { localStorage.setItem(key, JSON.stringify(value)); return true; } catch (e) { return false; }
    },
    drop: function (key) { try { localStorage.removeItem(key); } catch (e) { /* storage blocked */ } }
  };

  const live = document.getElementById('live');
  /** Say something to a screen reader without moving focus. */
  function announce(msg) { if (live) { live.textContent = ''; setTimeout(function () { live.textContent = msg; }, 30); } }

  const tokenMeta = document.querySelector('meta[name="jobkit-token"]');
  // On a non-loopback server the page carries no token; the person types it and it lives in sessionStorage only.
  let TOKEN = (tokenMeta && tokenMeta.getAttribute('content')) || '';
  if (!TOKEN) { try { TOKEN = sessionStorage.getItem('jobkit-token') || ''; } catch (e) { /* storage blocked */ } }

  async function post(url, body) {
    let r;
    try {
      r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Jobkit-Token': TOKEN }, body: JSON.stringify(body) });
    } catch (e) {
      return { ok: false, body: { error: 'Could not reach the app. Check that it is still running, then try again.' } };
    }
    if (r.status === 401) return await tokenRefused();
    let j = {};
    try { j = await r.json(); } catch (e) { j = { error: 'The app sent a reply this page could not read.' }; }
    return { ok: r.ok, body: j };
  }

  // A 401 mid-session means the token changed: on a network-served app ask for it again; on a local one the app was restarted.
  function tokenRefused() {
    if (!(tokenMeta && tokenMeta.getAttribute('content'))) {
      try { sessionStorage.removeItem('jobkit-token'); } catch (e) { /* storage blocked */ }
      TOKEN = '';
      askToken(start, 'The access token was no longer accepted. Enter it again.');
      // the token screen owns the page now: the interrupted action never continues, so it cannot draw over it
      return new Promise(function () { /* never settles */ });
    }
    return { ok: false, body: { error: 'The app was restarted since this page was opened. Reload the page to continue.' } };
  }

  function emptyProfile() {
    return {
      schema_version: 1,
      contact: { name: '', email: '', phone: '', location: '', links: [] },
      summary: '', roles: [], skills: [], education: [], stories: [], answers: [],
      preferences: {
        home_location: { city: '', region: '', country: '', city_pattern: '' }, locations: [],
        seniority_floor: '', comp_floor: null, comp_currency: '', role_family: '', languages: [],
        branch_ranks: {}, branch_weights: {}, skip_lists: { companies: [], titles: [], keywords: [] }, scoring_axes: []
      }
    };
  }

  /** One call to the local API. `signal` lets a timed-out action drop the request. Always resolves to {ok, body}. */
  async function api(method, url, body, signal, extra) {
    let r;
    const opts = body === undefined ? { method: method, headers: { 'X-Jobkit-Token': TOKEN } } : { method: method, headers: { 'Content-Type': 'application/json', 'X-Jobkit-Token': TOKEN }, body: JSON.stringify(body) };
    if (signal) opts.signal = signal;
    if (extra) Object.keys(extra).forEach(function (k) { opts.headers[k] = extra[k]; });
    try {
      r = await fetch(url, opts);
    } catch (e) { return { ok: false, body: { error: 'Could not reach the app. Check that it is still running, then try again.' } }; }
    if (r.status === 401) return await tokenRefused();
    let j = {};
    try { j = await r.json(); } catch (e) { j = { error: 'The app sent a reply this page could not read.' }; }
    // the saved profile's revision, sent with GET /api/profile: a save from an older copy is refused (409)
    return { ok: r.ok, status: r.status, body: j, revision: (r.headers && r.headers.get && r.headers.get('X-Profile-Revision')) || '' };
  }

  // ---- the one helper behind every action button ---------------------------------------------
  // While it runs the button is disabled and reads its busy label. A failure, or no answer in 15 seconds, puts
  // the reason and a Retry button next to it (role="alert"); it is never only a passing message.

  function errorSlot(btn) {
    if (btn._slot && btn._slot.isConnected) return btn._slot;
    const slot = el('span', { 'class': 'inline-error', role: 'alert', hidden: 'hidden' });
    if (btn.parentNode) btn.parentNode.insertBefore(slot, btn.nextSibling);
    btn._slot = slot;
    return slot;
  }
  function clearError(host) { if (host) { host.textContent = ''; host.hidden = true; } }
  function showError(host, reason, retry, extra) {
    if (!host) return;
    host.textContent = '';
    host.hidden = false;
    host.appendChild(el('span', { 'class': 'reason', text: reason }));
    if (retry) host.appendChild(el('button', { type: 'button', 'class': 'retry small', text: 'Retry', onclick: retry }));
    (extra || []).forEach(function (n) { host.appendChild(n); });
  }
  /** opts: busy (label while running), run(signal) -> {ok, body}, timeout (ms, default 15 s), host (where the
      error goes; default: right after the button), done(body), failed(reason), extra(reason) -> nodes for the error. */
  function action(btn, opts) {
    if (btn.disabled) return Promise.resolve(null);
    const label = btn.textContent;
    const host = opts.host || errorSlot(btn);
    const ctl = typeof AbortController === 'function' ? new AbortController() : null;
    clearError(host);
    return L.runAction({
      timeoutMs: opts.timeout || ACTION_TIMEOUT,
      onTimeout: function () { if (ctl) ctl.abort(); },
      run: function () { return opts.run(ctl ? ctl.signal : undefined); },
      onState: function (s, v) {
        if (s === 'busy') {
          btn.disabled = true; btn.setAttribute('aria-busy', 'true'); btn.textContent = opts.busy || 'Working…';
          return;
        }
        btn.disabled = false; btn.removeAttribute('aria-busy'); btn.textContent = label;
        if (s === 'error') showError(host, v, function () { action(btn, opts); }, opts.extra ? opts.extra(v) : null);
      }
    }).then(function (r) {
      if (r.ok && opts.done) opts.done(r.value);
      if (!r.ok && opts.failed) opts.failed(r.value);
      return r;
    });
  }
  function button(text, attrs, onclick) {
    const a = { type: 'button', text: text };
    Object.keys(attrs || {}).forEach(function (k) { a[k] = attrs[k]; });
    if (onclick) a.onclick = onclick;
    return el('button', a);
  }
  /** Placeholder rows for a pane that is waiting on the app: never an empty space. */
  function skeleton(rows, label) {
    const kids = [el('span', { 'class': 'sr-only', text: label || 'Loading…' })];
    for (let i = 0; i < (rows || 3); i++) kids.push(el('div', { 'class': 'skel-row', 'aria-hidden': 'true' }, [el('span', { 'class': 'skel w40' }), el('span', { 'class': 'skel w70' })]));
    return el('div', { 'class': 'skeleton', 'aria-busy': 'true', role: 'status' }, kids);
  }
  function errorBox(message, retry) {
    const kids = [el('p', { text: message })];
    if (retry) kids.push(button('Retry', { 'class': 'retry' }, retry));
    return el('div', { 'class': 'error-panel', role: 'alert', 'data-panel': 'error' }, kids);
  }

  function tags(cites, labels) {
    return el('span', { 'class': 'tags' }, (cites || []).map(function (c) {
      return el('span', { 'class': 'tag', title: (labels && labels[c]) || c, text: c });
    }));
  }

  // The download link carries no token: fetch the file with the header, then save it from a blob URL.
  async function saveFile(url, name, note) {
    try {
      const r = await fetch(url, { headers: { 'X-Jobkit-Token': TOKEN } });
      if (!r.ok) throw new Error('bad status');
      const href = URL.createObjectURL(await r.blob());
      const a = el('a', { href: href, download: name });
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(function () { URL.revokeObjectURL(href); }, 10000);
    } catch (e) { note.textContent = 'Could not download the file. Export it again.'; }
  }

  function showExport(box, body) {
    box.textContent = '';
    const a = body.ats || {};
    const note = el('span', { 'class': 'muted', role: 'status' });
    // body.file is this posting's own copy (out/<posting>/<name>); body.name is the name the saved file gets
    const shown = body.name || body.file;
    const link = el('a', { href: body.url, download: shown, 'class': 'download', text: 'Download ' + shown, onclick: function (ev) { ev.preventDefault(); saveFile(body.url, shown, note); } });
    const kids = [el('p', {}, [link, note])];
    if (!a.ran) kids.push(el('p', { 'class': 'caution ats', text: '\u26a0 The reading-order check did not run, so this file is not checked. ' + (a.note || '') }));
    else {
      kids.push(el('p', { 'class': 'ats ' + (a.ok ? 'ok' : 'caution'), text: a.ok ? 'ATS check passed: the name comes first and the text can be read.' : 'ATS check found problems:' }));
      if (!a.ok) kids.push(el('ul', {}, a.warnings.map(function (w) { return el('li', { text: w }); })));
    }
    box.appendChild(el('div', { 'class': 'panel', 'data-panel': 'exported', role: 'status' }, kids));
  }

  function localToday() {
    const d = new Date();
    const two = function (n) { return (n < 10 ? '0' : '') + n; };
    return d.getFullYear() + '-' + two(d.getMonth() + 1) + '-' + two(d.getDate());
  }

  // You apply by hand with the PDFs; this only records that you did, with the file names and a date. Nothing is sent.
  function markAppliedBox(postingId, used) {
    const msg = el('span', { 'class': 'muted', role: 'status' });
    const btn = button('Mark as applied', { 'class': 'mark-applied-now' }, function () {
      action(btn, { busy: 'Recording…',
        run: function (sig) { return api('POST', '/api/applications/' + encodeURIComponent(postingId) + '/status', { status: 'applied', applied_on: localToday(), resume: used.resume, cover: used.cover }, sig); },
        done: function () { msg.textContent = ' Recorded as applied today. See it under Applications.'; } });
    });
    return el('p', {}, [btn, msg]);
  }

  // ---- the list of ranked postings: loaded once, kept, refreshed in the background -----------

  const listeners = {};
  function on(name, fn) { (listeners[name] = listeners[name] || []).push(fn); return function () { listeners[name] = listeners[name].filter(function (f) { return f !== fn; }); }; }
  function emit(name) { (listeners[name] || []).slice().forEach(function (fn) { try { fn(); } catch (e) { /* one listener must not stop the rest */ } }); }

  const LIST_KEY = 'jobkit-list';
  const list = state.list = { rows: [], loaded: false, loading: null, error: '', rankedAt: '', stale: false, progress: null, savedAt: null, fromSaved: false, tookMs: null };
  let pollTimer = null;
  function restoreSavedList() {
    const saved = store.get(LIST_KEY, null);
    if (saved && Array.isArray(saved.picks) && typeof saved.at === 'number') {
      list.rows = saved.picks; list.savedAt = saved.at; list.fromSaved = true; list.rankedAt = saved.ranked_at || '';
    }
  }
  /** Fetch the ranked list. The rows on screen stay until the answer is in; listeners hear 'list' at the start
      and at the end. While the app says the ranking is stale, ask again every 2 seconds. */
  function loadList() {
    if (list.loading) return list.loading;
    clearTimeout(pollTimer);
    const t0 = Date.now();
    list.loading = api('GET', '/api/picks?include_skipped=1').then(function (r) {
      list.loading = null;
      if (!r.ok) { list.error = r.body.error || 'Could not load the list.'; emit('list'); return false; }
      const b = r.body || {};
      list.rows = Array.isArray(b.picks) ? b.picks : [];
      list.loaded = true; list.error = ''; list.fromSaved = false; list.savedAt = Date.now(); list.tookMs = Date.now() - t0;
      list.rankedAt = typeof b.ranked_at === 'string' ? b.ranked_at : '';
      list.stale = b.stale === true;
      list.progress = b.progress && typeof b.progress.done === 'number' && typeof b.progress.total === 'number' ? b.progress : null;
      if (!store.set(LIST_KEY, { at: list.savedAt, ranked_at: list.rankedAt, picks: list.rows })) store.drop(LIST_KEY);
      if (list.stale) pollTimer = setTimeout(loadList, 2000);
      emit('list');
      return true;
    });
    emit('list');
    return list.loading;
  }
  function rowById(id) { return list.rows.find(function (r) { return r.posting_id === id; }) || null; }
  function counts() {
    let fresh = 0, picked = 0;
    list.rows.forEach(function (r) { if (r.state === 'picked') picked++; else if (r.state !== 'skipped') fresh++; });
    return { fresh: fresh, picked: picked, known: list.loaded || list.fromSaved };
  }

  // ---- the shell: sidebar, routes, keys ---------------------------------------------------------

  const routes = {};
  function route(name, fn) { routes[name] = fn; }
  function parseHash(h) { return L.parseHash(h === undefined ? location.hash : h); }
  function go(name, arg) {
    const h = '#/' + name + (arg ? '/' + encodeURIComponent(arg) : '');
    if (location.hash === h) render(); else location.hash = h;
  }
  function setText(id, text, label) {
    const n = document.getElementById(id);
    if (!n) return;
    n.textContent = text;
    if (label) n.setAttribute('aria-label', label); else n.removeAttribute('aria-label');
  }
  function providerLabel(p) {
    if (!p || p.kind === 'off' || !p.kind) return p && p.problem ? 'needs fixing' : 'off';
    if (p.kind === 'api') return 'API';
    const prog = String((p.argv || [''])[0]).split(/[\\/]/).pop().toLowerCase().replace(/\.(exe|cmd|bat)$/, '');
    return prog === 'claude' ? 'Claude Code (own CLI)' : prog === 'codex' ? 'Codex (own CLI)' : 'own CLI (' + prog + ')';
  }
  // The unplaced lines and the over-cap answers live in the data folder (/api/review-lists), so a reload or a second
  // browser shows the same lists; state.review is this page's copy of them.
  state.review = { unplaced: [], over_cap: [], error: '' };
  function unplaced() { return L.reviewLines(state.review.unplaced); }
  function saveReview(kind, items) {
    state.review[kind] = items.slice();
    const body = {}; body[kind] = items;
    return api('PUT', '/api/review-lists', body).then(function (r) {
      if (!r.ok) state.review.error = r.body.error || 'Could not save the list in the data folder.';
      return r;
    });
  }
  function setUnplaced(items) {
    return saveReview('unplaced', L.reviewLines(items).map(function (u) {
      const o = { section: String(u.section || ''), text: String(u.text || '') };
      if (u.over_cap === true) o.over_cap = true;
      return o;
    }));
  }
  async function loadReview() {
    const r = await api('GET', '/api/review-lists');
    if (!r.ok) { state.review.error = r.body.error || 'Could not read the review lists.'; return; }
    state.review.unplaced = r.body.unplaced || []; state.review.over_cap = r.body.over_cap || []; state.review.error = r.body.error || '';
    // a list kept by this browser before the lists moved to the data folder is moved there once
    const old = store.get('jobkit-unplaced', null);
    if (Array.isArray(old)) {
      if (old.length && !state.review.unplaced.length) await setUnplaced(old);
      store.drop('jobkit-unplaced');
    }
  }
  function paintShell() {
    const c = counts();
    setText('count-new', c.known ? String(c.fresh) : '', c.known ? c.fresh + ' new postings' : '');
    setText('count-picks', c.known ? String(c.picked) : '', c.known ? c.picked + ' picks' : '');
    const p = state.profile;
    setText('who', p && p.contact && p.contact.name ? p.contact.name : '');
    const n = p ? L.profileProblems(p).length + unplaced().length : 0;
    setText('count-profile', n ? '!' + n : '', n ? n + ' things to check' : '');
    setText('provider-line', 'Provider: ' + providerLabel(state.provider));
  }
  async function loadProvider() {
    const r = await api('GET', '/api/provider');
    if (r.ok) { state.provider = r.body; paintShell(); emit('provider'); }
    return r;
  }
  let setupReady = false;
  function render() {
    if (!state.profile && !setupReady) return;
    const r = parseHash();
    if (JK.cleanup) { try { JK.cleanup(); } catch (e) { /* the old screen is gone anyway */ } }
    JK.cleanup = null; JK.keys = null; JK.dirty = null;
    app.className = '';
    if (!state.profile) return r.name === 'settings' ? routes.settings() : upload();
    const name = routes[r.name] ? r.name : 'new';
    Array.prototype.forEach.call(side.querySelectorAll('[data-nav]'), function (a) {
      const here = a.getAttribute('data-nav') === (name === 'pick' ? 'picks' : name === 'mail' || name === 'coach' ? 'modules' : name);
      if (here) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
    routes[name](r.arg);
  }
  let lastHash = location.hash, skipHashEvent = false;
  window.addEventListener('hashchange', function () {
    if (skipHashEvent) { skipHashEvent = false; return; }
    if (JK.dirty && JK.dirty() && !window.confirm('You have changes on this page that are not saved. Leave without saving them?')) {
      skipHashEvent = true; location.hash = lastHash; return;
    }
    lastHash = location.hash;
    render();
    app.focus({ preventScroll: true });
  });
  window.addEventListener('beforeunload', function (ev) { if (JK.dirty && JK.dirty()) { ev.preventDefault(); ev.returnValue = ''; } });

  const search = document.getElementById('search');
  function typing(t) {
    if (!t || !t.tagName) return false;
    if (t.tagName === 'INPUT') return !/^(checkbox|radio|button|submit)$/.test(t.type);
    return t.isContentEditable || /^(TEXTAREA|SELECT)$/.test(t.tagName);
  }
  document.addEventListener('keydown', function (ev) {
    if (ev.ctrlKey || ev.metaKey || ev.altKey || !state.profile || side.hidden) return;
    if (ev.key === 'Escape' && ev.target === search) { search.blur(); app.focus({ preventScroll: true }); return; }
    if (typing(ev.target) || document.querySelector('dialog[open]')) return;
    if (ev.key === '/') { ev.preventDefault(); search.focus(); search.setSelectionRange(0, search.value.length); return; }
    const fn = JK.keys && JK.keys[ev.key];
    if (fn) { ev.preventDefault(); fn(ev); }
  });
  if (search) {
    search.addEventListener('input', function () { state.query = search.value; emit('query'); });
    search.addEventListener('keydown', function (ev) { if (ev.key === 'Enter' && parseHash().name !== 'new') go('new'); });
  }
  on('list', paintShell);

  // ---- applications, interviews, modules and mail triage: unchanged screens ----------------------------

  function home() { go('new'); }

  const STATUS_ORDER = ['applied', 'interviewing', 'offer', 'picked', 'rejected', 'withdrawn', 'closed', 'dismissed', 'other', 'archived'];
  const STATUS_LABEL = { picked: 'Picked', applied: 'Applied', interviewing: 'Interviewing', offer: 'Offer', rejected: 'Rejected', withdrawn: 'Withdrawn', closed: 'Closed', dismissed: 'Dismissed', other: 'Other', archived: 'Archived' };

  function applicationsScreen() {
    const list = el('div', { id: 'applications-list' });

    const KINDS = ['phone screen', 'technical', 'onsite', 'take-home', 'other'];
    const OUTCOMES = [['pending', 'Pending'], ['passed', 'Passed'], ['rejected', 'Rejected'], ['no-news', 'No news']];

    function interviewsSection(a, rounds, reload, send, msg) {
      async function post(url, body) {
        const r = await api('POST', url, body);
        if (!r.ok) { msg.textContent = r.body.error || 'Could not save that.'; msg.className = 'caution'; return null; }
        return r.body;
      }
      function round(iv) {
        const badges = [el('span', { 'class': 'badge kind', text: iv.kind })];
        if (iv.upcoming) badges.push(el('span', { 'class': 'badge upcoming', text: iv.days_until === 0 ? 'Today' : 'In ' + iv.days_until + ' day' + (iv.days_until === 1 ? '' : 's') }));
        if (iv.overdue_debrief) badges.push(el('span', { 'class': 'badge due overdue-debrief', text: 'Debrief overdue' }));
        const line = [iv.scheduled_on + (iv.scheduled_time ? ' ' + iv.scheduled_time : ''), iv['with'] ? 'with ' + iv['with'] : ''].filter(Boolean).join(' \u00b7 ');
        const outcome = el('p', { 'class': 'outcomes' }, OUTCOMES.map(function (o) {
          return el('button', { type: 'button', 'class': 'outcome-' + o[0], 'aria-pressed': iv.outcome === o[0] ? 'true' : 'false', text: o[1] + (iv.outcome === o[0] ? ' (set)' : ''),
            onclick: async function () { if (await post('/api/interviews/' + encodeURIComponent(iv.id), { outcome: o[0] })) reload(); } });
        }));
        const debrief = el('textarea', { rows: '3', 'class': 'debrief', 'aria-label': 'Debrief for the ' + iv.kind + ' on ' + iv.scheduled_on });
        debrief.value = iv.debrief || '';
        const qs = el('textarea', { rows: '3', 'class': 'questions', 'aria-label': 'Questions asked, one per line' });
        qs.value = (iv.questions || []).join('\n');
        return el('li', { 'class': 'round', 'data-round': iv.id }, [
          el('p', { 'class': 'meta' }, badges), el('p', { text: line }),
          iv.prep ? el('p', { 'class': 'muted', text: 'Prep: ' + iv.prep }) : el('span'),
          outcome,
          el('label', { 'class': 'field' }, [el('span', { text: 'Questions asked (one per line)' }), qs]),
          el('label', { 'class': 'field' }, [el('span', { text: 'Debrief' }), debrief]),
          el('p', {}, [
            el('button', { type: 'button', 'class': 'save-debrief', text: 'Save debrief',
              onclick: async function () { if (await post('/api/interviews/' + encodeURIComponent(iv.id), { debrief: debrief.value, questions: qs.value.split('\n') })) reload(); } }),
            el('button', { type: 'button', 'class': 'delete-round', text: 'Delete round',
              onclick: async function () { if (window.confirm('Delete this interview round? This cannot be undone.') && await post('/api/interviews/' + encodeURIComponent(iv.id) + '/delete', {})) reload(); } })
          ])
        ]);
      }
      const kind = el('select', { 'class': 'iv-kind', 'aria-label': 'Kind of interview' }, KINDS.map(function (k) { return el('option', { value: k, text: k }); }));
      const when = el('input', { type: 'date', 'class': 'iv-date', 'aria-label': 'Interview date', value: localToday() });
      const time = el('input', { type: 'time', 'class': 'iv-time', 'aria-label': 'Interview time (optional)' });
      const who = el('input', { type: 'text', 'class': 'iv-with', 'aria-label': 'Who you are meeting', maxlength: '200' });
      const prep = el('textarea', { rows: '2', 'class': 'iv-prep', 'aria-label': 'Prep notes' });
      const kids = [el('h4', { text: 'Interviews (' + rounds.length + ')' })];
      if (rounds.length) kids.push(el('ul', { 'class': 'rounds' }, rounds.map(round)));
      if (rounds.length && a.stored_status === 'applied') {
        kids.push(el('p', { 'class': 'suggest' }, [el('span', { 'class': 'muted', text: 'This posting is still marked applied. ' }),
          el('button', { type: 'button', 'class': 'suggest-interviewing', text: 'Set interviewing', onclick: function () { send('status', { status: 'interviewing' }, msg); } })]));
      }
      kids.push(el('details', { 'class': 'add-round' }, [el('summary', { text: 'Add an interview' }),
        el('p', {}, [el('label', { 'class': 'inline' }, [el('span', { text: 'Kind ' }), kind]), el('label', { 'class': 'inline' }, [el('span', { text: 'Date ' }), when]),
          el('label', { 'class': 'inline' }, [el('span', { text: 'Time ' }), time])]),
        el('label', { 'class': 'field' }, [el('span', { text: 'With' }), who]),
        el('label', { 'class': 'field' }, [el('span', { text: 'Prep notes' }), prep]),
        el('p', {}, [el('button', { type: 'button', 'class': 'add-round-btn', text: 'Add interview', onclick: async function () {
          const b = await post('/api/postings/' + encodeURIComponent(a.posting_id) + '/interviews',
            { kind: kind.value, scheduled_on: when.value, scheduled_time: time.value, 'with': who.value, prep: prep.value });
          if (b) reload();
        } })])]));
      return el('div', { 'class': 'interviews', 'data-id': a.posting_id }, kids);
    }

    function card(a, rounds) {
      async function send(action, body, msg) {
        const r = await api('POST', '/api/applications/' + encodeURIComponent(a.posting_id) + '/' + action, body);
        if (!r.ok) { msg.textContent = r.body.error || 'Could not save that.'; msg.className = 'caution'; return; }
        load();
      }
      const msg = el('p', { role: 'status', 'class': 'muted' });
      const head = [el('span', { 'class': 'badge status', text: STATUS_LABEL[a.status] || a.status })];
      if (a.imported_status != null) head.push(el('span', { text: ' Imported status: ' + (a.imported_status || '(blank)') + (a.discovered ? ' · Discovered ' + a.discovered : '') }));
      if (a.follow_up_due) head.push(el('span', { 'class': 'badge due', text: 'Follow up due' }));
      const meta = [a.applied_on ? 'Applied ' + a.applied_on : '', a.days_since_change + ' day' + (a.days_since_change === 1 ? '' : 's') + ' since last change',
        a.follow_up_on ? 'Follow up ' + a.follow_up_on : '', a.resume ? 'Resume: ' + a.resume : '', a.cover ? 'Cover note: ' + a.cover : ''].filter(Boolean).join(' \u00b7 ');
      const date = el('input', { type: 'date', 'class': 'applied-date', value: a.applied_on || localToday() });
      const btns = [];
      if (a.stored_status !== 'applied') {
        btns.push(el('label', { 'class': 'inline' }, [el('span', { text: 'Applied on ' }), date]));
        btns.push(el('button', { type: 'button', 'class': 'mark-applied', text: 'Mark applied', onclick: function () { send('status', { status: 'applied', applied_on: date.value || undefined }, msg); } }));
      }
      ['interviewing', 'offer', 'rejected', 'withdrawn', 'closed', 'picked'].forEach(function (s) {
        if (s !== a.stored_status) btns.push(el('button', { type: 'button', 'class': 'set-' + s, text: 'Set ' + STATUS_LABEL[s].toLowerCase(), onclick: function () { send('status', { status: s }, msg); } }));
      });
      if (a.archived) btns.push(el('button', { type: 'button', 'class': 'unarchive', text: 'Unarchive', onclick: function () { send('status', { status: a.stored_status, note: 'unarchived' }, msg); } }));
      const notes = el('textarea', { rows: '3', 'class': 'notes', 'aria-label': 'Notes for ' + a.title });
      notes.value = a.notes || '';
      const fu = el('input', { type: 'date', 'class': 'follow-up', 'aria-label': 'Follow-up date', value: a.follow_up_on || '' });
      const hist = el('ul', { 'class': 'history' }, a.history.slice().reverse().map(function (h) {
        return el('li', { text: h.on + ' \u2014 ' + h.status + (h.note ? ': ' + h.note : '') });
      }));
      return el('div', { 'class': 'card application', 'data-status': a.status, 'data-id': a.posting_id }, [
        el('h3', { text: a.title + (a.company ? ' at ' + a.company : '') }),
        el('p', { 'class': 'meta' }, head), el('p', { 'class': 'muted', text: meta }),
        el('p', {}, btns),
        el('label', { 'class': 'field' }, [el('span', { text: 'Notes' }), notes]),
        el('p', {}, [el('button', { type: 'button', 'class': 'save-notes', text: 'Save notes', onclick: function () { send('note', { notes: notes.value }, msg); } })]),
        el('p', {}, [el('label', { 'class': 'inline' }, [el('span', { text: 'Follow up on ' }), fu]),
          el('button', { type: 'button', 'class': 'save-follow-up', text: 'Save follow-up', onclick: function () { send('follow-up', { follow_up_on: fu.value }, msg); } })]),
        msg,
        interviewsSection(a, rounds || [], load, send, msg),
        el('details', {}, [el('summary', { text: 'History (' + a.history.length + ')' }), hist])
      ]);
    }

    async function load() {
      const r = await api('GET', '/api/applications');
      const ivr = await api('GET', '/api/interviews');
      const byPosting = {};
      (ivr.ok ? ivr.body.interviews : []).forEach(function (iv) { (byPosting[iv.posting_id] = byPosting[iv.posting_id] || []).push(iv); });
      list.textContent = '';
      if (!r.ok) return list.appendChild(el('p', { 'class': 'caution', text: r.body.error || 'Could not load your applications.' }));
      const rows = r.body.applications;
      if (!rows.length) return list.appendChild(el('p', { id: 'empty-applications', text: 'Nothing tracked yet. Pick a posting, or use Mark as applied after you export.' }));
      list.appendChild(el('p', { 'class': 'muted', text: 'Picked or applied postings with no change for ' + r.body.archive_after_days + ' days show as archived. Any change brings them back.' }));
      STATUS_ORDER.forEach(function (s) {
        const group = rows.filter(function (a) { return a.status === s; });
        if (!group.length) return;
        list.appendChild(el('h2', { text: STATUS_LABEL[s] + ' (' + group.length + ')' }));
        group.forEach(function (a) { list.appendChild(card(a, byPosting[a.posting_id])); });
      });
    }

    show(
      el('h1', { 'data-screen': 'applications', text: 'Applications' }),
      el('p', { 'class': 'muted', text: 'You apply by hand with your exported PDFs. This list is only your own record; nothing is sent anywhere.' }),
      el('p', {}, [el('button', { type: 'button', id: 'applications-back', text: 'Back to the list', onclick: home })]),
      list
    );
    load();
  }

  function modulesScreen() {
    const msg = el('p', { id: 'modules-msg', role: 'status', 'class': 'muted' });
    const box = el('div', { id: 'modules-list' });
    async function load() {
      const r = await api('GET', '/api/modules');
      box.replaceChildren();
      if (!r.ok) { msg.textContent = r.body.error || 'Could not load the modules.'; return; }
      r.body.modules.forEach(function (m) { box.appendChild(card(m)); });
    }
    function card(m) {
      const kids = [
        el('h3', { text: m.title }),
        el('p', {}, [el('span', { 'class': 'badge module-state' + (m.enabled ? '' : ' skipped'), 'data-state': m.enabled ? 'on' : 'off', text: m.enabled ? 'On' : 'Off' })]),
        el('p', { text: m.description }),
        el('p', { 'class': 'label', text: 'Risk' }),
        el('p', { text: m.risk })
      ];
      if (m.id === 'mail-triage') kids.push(el('p', { text: 'Enable this module and choose Open Mail triage. In Mail folder on this computer, paste the full local path to your .eml folder, Maildir root or mbox file. Press Save folder, then Scan.' }));
      if (m.id.startsWith('scraper-')) kids.push(el('p', { text: 'After enabling, enter keywords and location in Sources, choose whether remote is fine and press Fetch now. A block stops this source for the rest of the UTC day.' }));
      if (m.note) kids.push(el('p', { 'class': 'muted', text: m.note }));
      if (m.id === 'interview-prep') kids.push(el('p', { text: 'Enable this module and choose Open Interview prep. Choose a posting you track, paste the recruiter email or format notes if you have them, and press Make prep session.' }));
      if (m.enabled && m.id === 'interview-prep') kids.push(el('p', {}, [el('button', { type: 'button', id: 'coach-open', text: 'Open Interview prep', onclick: function () { go('coach'); } })]));
      if (m.enabled && m.id === 'mail-triage') kids.push(el('p', {}, [el('button', { type: 'button', id: 'mail-open', text: 'Open Mail triage', onclick: function () { mailScreen(); } })]));
      kids.push(el('p', {}, [m.enabled
        ? el('button', { type: 'button', 'class': 'module-disable', text: 'Disable', onclick: async function () {
            const r = await api('POST', '/api/modules/' + encodeURIComponent(m.id) + '/disable', {});
            msg.textContent = r.ok ? m.title + ' is off.' : (r.body.error || 'Could not turn it off.');
            load();
          } })
        : el('button', { type: 'button', 'class': 'module-enable', text: 'Enable', onclick: function () { confirmScreen(m); } })]));
      return el('section', { 'class': 'card module-card', 'data-module': m.id }, kids);
    }
    function confirmScreen(m) {
      const status = el('p', { id: 'confirm-msg', role: 'status', 'class': 'muted' });
      const tick = el('input', { type: 'checkbox', id: 'understand' });
      const go = el('button', { type: 'button', id: 'confirm-continue', text: 'Continue', disabled: 'disabled', onclick: async function () {
        const r = await api('POST', '/api/modules/' + encodeURIComponent(m.id) + '/enable', { nonce: nonce, understood: tick.checked });
        if (r.ok) { modulesScreen(); return; }
        status.textContent = r.body.error || 'Could not turn it on.';
        status.className = 'caution';
      } });
      tick.addEventListener('change', function () { go.disabled = !tick.checked; });
      let nonce = '';
      const textBox = el('div', { id: 'confirm-text', 'class': 'panel' });
      show(
        el('h1', { 'data-screen': 'module-confirm', text: 'Turn on ' + m.title + '?' }),
        textBox, status,
        el('label', { 'class': 'check' }, [tick, el('span', { text: ' I understand' })]),
        el('p', {}, [go, el('button', { type: 'button', id: 'confirm-cancel', text: 'Cancel', onclick: function () { modulesScreen(); } })])
      );
      api('POST', '/api/modules/' + encodeURIComponent(m.id) + '/confirm-text', {}).then(function (r) {
        if (!r.ok) { status.textContent = r.body.error || 'Could not load the confirm text.'; return; }
        nonce = r.body.nonce;
        r.body.text.split('\n\n').forEach(function (para) { textBox.appendChild(el('p', { text: para })); });
      });
    }
    show(
      el('h1', { 'data-screen': 'modules', text: 'Modules' }),
      el('p', { text: 'Optional modules are all off. A module does nothing, and makes no network call, until you turn it on here and confirm. You can turn it off again at any time.' }),
      msg, box,
      el('p', {}, [el('button', { type: 'button', id: 'modules-back', text: 'Back to the list', onclick: home })])
    );
    load();
  }

  function mailScreen() {
    const msg = el('p', { id: 'mail-msg', role: 'status', 'class': 'muted' });
    const list = el('div', { id: 'mail-proposals' });
    const folder = field('Mail folder on this computer (a folder of .eml files, a Maildir or an mbox file)', '');
    folder.input.id = 'mail-folder';
    const counts = el('p', { id: 'mail-counts', 'class': 'muted' });
    function showCounts(c) {
      counts.textContent = c ? ('Last scan: ' + c.messages + ' messages read, ' + c.proposals + ' proposals, ' + c.flagged + ' flagged, ' +
        c.unmatched + ' not about a tracked posting, ' + c.dismissed + ' dismissed earlier' + (c.stopped_at_cap ? '. The size limit was reached, so some mail was not read.' : '.')) : '';
    }
    function card(p) {
      let node;
      const kids = [
        el('h3', { text: p.posting || 'A message that matches no tracked posting' }),
        el('p', {}, [
          el('span', { 'class': 'badge mail-status', text: p.flagged ? 'Not classified' : ({ acknowledged: 'Application received', interview_invite: 'Interview invite', rejected: 'Rejected', offer: 'Offer', other: 'No status change' }[p.proposed_status] || 'Other') }),
          p.flagged ? el('span', { 'class': 'badge caution mail-flag', text: ' Flagged: looks like instructions' }) : el('span')
        ]),
        el('p', { 'class': 'muted', text: 'Why: ' + p.reason }),
        el('p', { 'class': 'label', text: 'Snippet (untrusted text, shown escaped)' }),
        el('p', { 'class': 'mail-snippet', text: p.snippet || '(empty)' })
      ];
      const row = [];
      if (p.applies_status && p.posting_id && !p.flagged) {
        row.push(el('button', { type: 'button', 'class': 'mail-accept', text: 'Accept: set status to ' + p.applies_status, onclick: async function () {
          const r = await api('POST', '/api/applications/' + encodeURIComponent(p.posting_id) + '/status', { status: p.applies_status, note: 'from a mail proposal' });
          if (!r.ok) { msg.textContent = r.body.error || 'Could not change the status.'; return; }
          await api('POST', '/api/mail/dismiss', { message_ref: p.message_ref });
          msg.textContent = 'Status set to ' + p.applies_status + '.';
          node.remove();
        } }));
      }
      row.push(el('button', { type: 'button', 'class': 'mail-dismiss', text: 'Dismiss', onclick: async function () {
        const r = await api('POST', '/api/mail/dismiss', { message_ref: p.message_ref });
        if (!r.ok) { msg.textContent = r.body.error || 'Could not dismiss that.'; return; }
        node.remove();
      } }));
      kids.push(el('p', {}, row));
      node = el('section', { 'class': 'card mail-card', 'data-flagged': p.flagged ? 'yes' : 'no' }, kids);
      return node;
    }
    function render(proposals) {
      list.replaceChildren();
      if (!proposals.length) { list.appendChild(el('p', { id: 'mail-empty', text: 'No proposals. Nothing in the folder looked like news about a posting you track.' })); return; }
      proposals.forEach(function (p) { list.appendChild(card(p)); });
    }
    show(
      el('h1', { 'data-screen': 'mail', text: 'Mail triage' }),
      el('p', { text: 'Reads saved mail from a folder on this computer and proposes status changes. Nothing is sent, deleted, moved or marked, and nothing changes until you press Accept. Message text is untrusted: it is never followed as an instruction.' }),
      folder.node,
      el('p', {}, [
        el('button', { type: 'button', id: 'mail-save', text: 'Save folder', onclick: async function () {
          const r = await api('POST', '/api/mail/folder', { path: folder.input.value });
          msg.textContent = r.ok ? 'Folder saved.' : (r.body.error || 'Could not save that folder.');
        } }),
        el('button', { type: 'button', id: 'mail-scan', text: 'Scan', onclick: async function () {
          msg.textContent = 'Scanning...';
          const r = await api('POST', '/api/mail/scan', {});
          if (!r.ok) { msg.textContent = r.body.error || 'Could not scan.'; return; }
          msg.textContent = 'Scan finished.';
          showCounts(r.body.counts);
          render(r.body.proposals);
        } })
      ]),
      msg, counts, list,
      el('p', {}, [el('button', { type: 'button', id: 'mail-back', text: 'Back to modules', onclick: function () { modulesScreen(); } })])
    );
    api('GET', '/api/mail/state').then(function (r) {
      if (!r.ok) { msg.textContent = r.body.error || 'Could not load.'; return; }
      folder.input.value = r.body.folder || '';
      showCounts(r.body.last_scan);
    });
  }


  // ---- fit check panel, shown in the selected posting ------------------------------------------------

    function fitPanel(p) {
      const box = el('section', { 'class': 'fit-panel', 'data-panel': 'fit', 'aria-live': 'polite' });
      const base = '/api/postings/' + encodeURIComponent(p.posting_id) + '/fit';
      const LABEL = { evidenced: 'Evidenced', partial: 'Partial', plausible: 'Plausible', absent: 'Absent' };

      function render(v) {
        const kids = [el('h4', { text: 'Fit check' })];
        const cov = v.coverage || {};
        kids.push(el('p', { 'class': 'muted fit-coverage', text: cov.percent === null || cov.percent === undefined ? 'No stated requirements were found in this posting.' :
          'Coverage ' + cov.percent + '% of ' + cov.hard_total + ' stated requirements (worked out from the rows below each time).' }));
        if (v.dismissal && v.dismissal.signal) kids.push(el('p', { 'class': 'fit-dismissal caution', role: 'note', text: v.dismissal.message }));
        kids.push(el('table', { 'class': 'fit-matrix' }, [
          el('thead', {}, [el('tr', {}, [el('th', { text: 'Requirement' }), el('th', { text: 'Status' }), el('th', { text: 'Evidence from your profile' })])]),
          el('tbody', {}, v.rows.map(function (r) {
            const ev = (r.evidence || []).map(function (i) { return (v.labels && v.labels[i]) || i; }).join('; ');
            const ans = r.answer ? ' (' + (r.answer.state || (r.answer.answer === 'no' ? 'declined' : 'complete')) + (r.answer.confirmed ? ', added to profile' : '') + ')' : '';
            // a declined question can be reopened once
            const undo = r.answer && r.answer.undo ? el('button', { type: 'button', 'class': 'link small fit-undo', text: 'Undo', onclick: async function () {
              const u = await api('POST', base + '/undo', { row_id: r.id });
              if (u.ok) load(u.body, 'Question reopened.');
            } }) : null;
            return el('tr', { 'data-row': r.id }, [
              el('td', { text: r.requirement + (r.hard ? '' : ' (nice to have)') }),
              el('td', {}, [el('span', { 'class': 'badge fit-' + r.status, text: LABEL[r.status] })]),
              el('td', {}, [el('span', { text: (ev || 'none') + ans }), undo])]);
          }))]));
        if (v.questions.length) {
          kids.push(el('p', { 'class': 'label fit-round', text: 'Up to ' + v.max_questions + ' questions for this posting; a thin answer gets one follow-up, never more' }));
          v.questions.forEach(function (q) {
            const ev = el('input', { type: 'text', 'class': 'fit-evidence', maxlength: '300', 'aria-label': 'One sentence on what you did' });
            const msg = el('span', { 'class': 'muted', role: 'status' });
            async function send(answer) {
              const r = await api('POST', base + '/answer', { row_id: q.row_id, answer: answer, evidence: ev.value });
              if (!r.ok) { msg.className = 'caution'; msg.textContent = r.body.error || 'Could not save that.'; return; }
              load(r.body);
            }
            const exits = q.exits || { never: 'I have never done that', enough: "That's all I have" };
            const head = q.follow_up
              ? [el('p', { text: 'Follow-up on: ' + q.requirement }), el('p', { 'class': 'fit-so-far', text: 'You said: ' + q.so_far }),
                 el('p', { 'class': 'fit-follow-up', text: q.follow_up_question }), el('p', { 'class': 'muted fit-reason', text: q.reason })]
              : [el('p', { text: 'Have you done this: ' + q.requirement + '?' })];
            kids.push(el('div', { 'class': 'fit-question', 'data-row': q.row_id, 'data-state': q.state || 'open' }, head.concat([
              el('p', { 'class': 'muted fit-would-add', text: q.would_add || '' }),
              el('label', { 'class': 'field' }, [el('span', { text: q.follow_up ? 'Add to your answer' : 'If yes, one sentence on what you did' }), ev]),
              el('p', {}, [el('button', { type: 'button', 'class': 'fit-yes', text: q.follow_up ? 'Add' : 'Yes', onclick: function () { send('yes'); } }),
                el('button', { type: 'button', 'class': 'fit-no', text: exits.never, onclick: function () { send('no'); } }),
                el('button', { type: 'button', 'class': 'fit-enough', text: exits.enough, onclick: function () { send('enough'); } }), msg])])));
          });
        } else if (v.rows.some(function (r) { return r.answer; })) {
          kids.push(el('p', { 'class': 'muted fit-round', text: 'No more questions for this posting.' }));
        }
        (v.proposals || []).forEach(function (pr) {
          const msg = el('span', { 'class': 'muted', role: 'status' });
          const text = el('input', { type: 'text', 'class': 'fit-proposal-text', maxlength: '300', 'aria-label': 'Sentence to add' });
          text.value = pr.text;
          // the skill is the person's own words: the posting's wording is only a placeholder, never a value
          const skill = el('input', { type: 'text', 'class': 'fit-proposal-skill', maxlength: '60', placeholder: pr.skill_hint || '', 'aria-label': 'Skill to add, in your own words' });
          const fields = pr.kind === 'bullet'
            ? [el('label', { 'class': 'field' }, [el('span', { text: 'New bullet' }), text]),
               el('label', { 'class': 'field' }, [el('span', { text: 'Skill to add, in your own words (optional; leave empty to add none)' }), skill])]
            : [el('label', { 'class': 'field' }, [el('span', { text: 'New skill, in your own words' }), skill])];
          // the provider may tighten the wording; it is used only if the fact guard passes (core/answer_bullets.py)
          const tighten = pr.kind === 'bullet' && JK.state.provider && JK.state.provider.kind && JK.state.provider.kind !== 'off'
            ? el('button', { type: 'button', 'class': 'small fit-draft', text: 'Tighten the wording', onclick: async function () {
              const r = await api('POST', base + '/draft', { row_id: pr.row_id });
              if (!r.ok) { msg.className = 'caution'; msg.textContent = r.body.error || 'Could not draft that.'; return; }
              text.value = r.body.text;
              msg.className = 'muted'; msg.textContent = r.body.by === 'provider' ? 'Drafted by your provider: check it.' : 'Kept your words: ' + (r.body.fallback || 'no change') + '.';
            } }) : null;
          kids.push(el('div', { 'class': 'fit-proposal', 'data-row': pr.row_id }, [
            el('p', { text: 'Make this a bullet? Your answer counts toward the fit now; it is printed only as a bullet you confirm. For: ' + pr.requirement })].concat(fields).concat(tighten ? [tighten] : []).concat([
            el('p', {}, [el('button', { type: 'button', 'class': 'fit-confirm', text: 'Confirm: add to profile', onclick: async function () {
              const r = await api('POST', base + '/confirm', { row_id: pr.row_id, text: text.value, skill: skill.value });
              if (!r.ok) { msg.className = 'caution'; msg.textContent = r.body.error || 'Could not add that.'; return; }
              load(r.body, 'Added to your profile.');
            } }), msg])])));
        });
        return kids;
      }

      async function load(v, note) {
        if (!v) {
          const r = await api('GET', base);
          if (!r.ok) { box.textContent = ''; box.appendChild(el('p', { 'class': 'caution', text: r.body.error || 'Could not load the fit check.' })); return; }
          v = r.body;
        }
        if (!v.labels) {
          const pr = await api('GET', '/api/profile');
          v.labels = {};
          if (pr.ok) {
            (pr.body.roles || []).forEach(function (ro) {
              v.labels[ro.id] = ro.title + ' at ' + ro.company;
              (ro.bullets || []).forEach(function (b) { v.labels[b.id] = b.text.length > 60 ? b.text.slice(0, 57) + '...' : b.text; });
            });
            (pr.body.skills || []).forEach(function (sk) { v.labels[sk.id] = sk.name; });
            (pr.body.stories || []).forEach(function (st) { v.labels[st.id] = st.title; });
          }
        }
        box.textContent = '';
        render(v).forEach(function (k) { box.appendChild(k); });
        if (note) box.appendChild(el('p', { 'class': 'ok fit-note', role: 'status', text: note }));
      }
      load();
      return box;
    }


  // ---- provider: the gear in the sidebar ---------------------------------------------------------

  function argvText(argv) { return (argv || []).map(function (a) { return a === '' ? '""' : a; }).join(' '); }
  function providerSentence(b) {
    if (!b || !b.kind || b.kind === 'off') return 'Provider: off.' + (b && b.problem ? ' ' + b.problem : ' Ranking, filters and the untailored resume work without one; tailoring needs one.');
    if (b.kind === 'command') return 'Provider: ' + providerLabel(b) + '. It runs on this computer as: ' + argvText(b.argv);
    return 'Provider: api (' + b.api + ', ' + b.model + ' at ' + b.base_url + '). The key is read from the environment.';
  }

  function providerScreen() {
    const status = el('p', { id: 'provider-status', role: 'status' });
    const cliBox = el('div', { id: 'provider-clis', 'class': 'cards' }, [skeleton(2, 'Looking for claude and codex on this computer…')]);
    const testOut = el('div', { id: 'provider-test-result' });
    const cmd = el('textarea', { id: 'provider-argv', rows: '5', 'aria-label': 'Command, one argument per line', spellcheck: 'false' });
    const msg = el('p', { id: 'provider-msg', role: 'status', 'class': 'muted' });
    const testBtn = button('Test connection', { id: 'provider-test' }, function () {
      testOut.textContent = '';
      action(testBtn, { busy: 'Testing…', timeout: 70000,
        run: function (sig) { return api('POST', '/api/provider/test', {}, sig); },
        done: function (b) {
          msg.textContent = '';
          testOut.appendChild(el('p', { 'class': 'ok', role: 'status', id: 'provider-test-ok', text: 'It answered in ' + b.seconds + ' s. Reply: ' + b.reply }));
        } });
    });
    const offBtn = button('Turn provider off', { id: 'provider-off' }, function () {
      action(offBtn, { busy: 'Turning off…', run: function (sig) { return api('PUT', '/api/provider', { kind: 'off' }, sig); },
        done: function (b) { cmd.value = ''; testOut.textContent = ''; msg.textContent = 'Provider is off.'; setProvider(b); } });
    });
    function setProvider(b) { state.provider = b; paintShell(); emit('provider'); paint(); }
    function paint() {
      const b = state.provider || { kind: 'off' };
      status.textContent = providerSentence(b);
      status.setAttribute('data-kind', b.kind || 'off');
      if (b.kind === 'command') cmd.value = b.argv.join('\n');
      const off = !b.kind || b.kind === 'off';
      testBtn.disabled = off; offBtn.disabled = off && !b.problem;
    }
    function cliCard(c) {
      const use = button('Use ' + c.label, { 'class': 'primary use-cli', 'data-cli': c.id }, function () {
        action(use, { busy: 'Saving…', run: function (sig) { return api('PUT', '/api/provider', { argv: c.argv }, sig); },
          done: function (b) { testOut.textContent = ''; msg.textContent = c.label + ' is set. Press Test connection to check that it answers.'; setProvider(b); } });
      });
      use.disabled = !c.usable;
      return el('section', { 'class': 'card cli', 'data-cli': c.id, 'data-found': c.found ? 'yes' : 'no' }, [
        el('h3', { text: c.label }),
        el('p', { 'class': c.found ? 'ok' : 'muted', text: c.found ? '✓ Found at ' + c.path : 'Not found on this computer.' }),
        c.usable ? el('p', { 'class': 'muted cmdline', text: 'One click sets: ' + argvText(c.argv) }) : null,
        c.found && c.note ? el('p', { 'class': 'caution', text: c.note }) : null,
        el('p', {}, [use])]);
    }
    const saveBtn = button('Save command', { id: 'provider-save' }, function () {
      // keep empty lines: the hardened form needs an empty argument after --tools
      const argv = cmd.value.split('\n').map(function (x) { return x.replace(/\r$/, ''); });
      if (argv.length && argv[argv.length - 1] === '') argv.pop();
      action(saveBtn, { busy: 'Saving…', run: function (sig) { return api('PUT', '/api/provider', { argv: argv }, sig); },
        done: function (b) { msg.textContent = 'Saved.'; setProvider(b); } });
    });
    show(
      el('h1', { 'data-screen': 'provider', text: 'Provider' }),
      status,
      el('p', { text: 'The provider is the model that writes a tailored draft. When you tailor a posting, exactly three things are sent in one request: the posting text, the profile items it needs (ids and wording of your roles, bullets and skills), and the instruction prompt. Nothing else: no data folder listing, no history.' }),
      el('p', { id: 'provider-import-note', text: 'One exception, only when you tick “Read it with my model” while reading a resume: ' + IMPORT_DISCLOSURE + ' That is the text of the files you upload, and nothing else from this computer.' }),
      el('h2', { text: 'Use the CLI you already have' }),
      el('p', { 'class': 'muted', text: 'The app looks for claude and codex on your PATH and reads only their --help. It never opens their login or settings files. One click sets a command: Claude Code with its tools off, Codex in its read-only sandbox. Your own login in that CLI does the rest. No keys.' }),
      cliBox,
      el('h2', { text: 'Check it' }),
      el('p', { 'class': 'muted', text: 'Test connection sends one tiny prompt ("Reply with the single word OK") through the provider and shows the reply or the error. It is the only honest check that the CLI is logged in.' }),
      el('p', { 'class': 'actions' }, [testBtn, offBtn]),
      testOut, msg,
      el('details', { id: 'provider-advanced', 'class': 'panel' }, [
        el('summary', { text: 'Advanced: type the command yourself, or use an API key' }),
        el('h3', { text: 'Command' }),
        el('p', { 'class': 'muted', text: 'The command that runs on your machine, one argument per line. The prompt goes to its standard input and its standard output is the answer. It is run as a list, never through a shell. Only known LLM CLIs are accepted (claude, llm, ollama, gemini, codex, aichat, sgpt); to use your own wrapper script, start the app from a shell that has SHORTLIST_EXTRA_PROGRAMS set to the interpreter or script path (this page cannot change that list). Commands with tool, edit or approve flags are refused. Example for a CLI with a print mode and tools disabled: your-cli, --print, --tools=, --strict-mcp-config. To disable tools you can instead leave an empty line after --tools; empty lines are kept as empty arguments, and only the last line break is ignored. Posting text is untrusted input to that CLI and may try to instruct it.' }),
        el('label', { 'class': 'field' }, [el('span', { text: 'Command, one argument per line' }), cmd]),
        el('p', {}, [saveBtn]),
        el('h3', { text: 'API' }),
        el('p', { 'class': 'muted', text: 'To use an API instead, set ANTHROPIC_API_KEY (or OPENAI_API_KEY) plus SHORTLIST_PROVIDER_BASE_URL and SHORTLIST_PROVIDER_MODEL in the environment before starting the app. Keys are never typed or stored here.' })
      ])
    );
    paint();
    loadProvider().then(paint);
    api('POST', '/api/provider/detect', {}).then(function (r) {
      cliBox.textContent = '';
      if (!r.ok) return cliBox.appendChild(errorBox(r.body.error || 'Could not look for a CLI.', providerScreen));
      r.body.clis.forEach(function (c) { cliBox.appendChild(cliCard(c)); });
    });
  }

  // ---- reading a resume: the built-in reader, or (only when ticked) the person's own provider ---------

  const IMPORT_DISCLOSURE = 'This sends the whole text of your resume and export to the provider you set up.';
  const IMPORT_WAIT = 310000;   // the provider may take up to 300 seconds for this one call

  /** Read uploaded files into a draft profile. Nothing is saved by this call. */
  function readUpload(files, useProvider, signal) {
    return api('POST', '/api/onboarding/extract', { files: files }, signal, useProvider ? { 'X-Jobkit-Import': 'provider' } : null);
  }

  /** What was read, shown before anything is saved: each entry with the text of the files it came from, every
   *  place where the provider and the built-in reader read the files differently, and every field the check refused
   *  with its reason (never the refused value). retry, when given, reads the same files with the provider again. */
  function importReview(draft, retry) {
    const how = draft.import || { by: 'reader' };
    const src = how.sources || {};
    const box = el('div', { 'class': 'import-review', id: 'import-review' });
    box.appendChild(el('p', { 'class': how.note ? 'caution' : 'muted', text: how.by === 'provider'
      ? 'Read by your provider. Each field below is text found in your files, quoted beside it; nothing is saved until you confirm.'
      : (how.note || 'Read by the built-in reader. Nothing is saved until you confirm.') }));
    function quote(keys) {
      const seen = [];
      keys.forEach(function (k) { const q = src[k]; if (q && seen.indexOf(q.text) < 0) seen.push(q.text); });
      if (!seen.length) return null;
      const doc = (src[keys.find(function (k) { return src[k]; })] || {}).doc || 'your files';
      return el('span', { 'class': 'detail src', text: 'In ' + (doc === 'resume' ? 'your resume' : doc) + ': ' + seen.map(function (t) { return '“' + t + '”'; }).join(' · ') });
    }
    const c = draft.contact || {};
    const rows = [];
    function row(label, value, keys) { if (value) rows.push(el('li', {}, [el('b', { text: label + ': ' }), el('span', { text: value }), quote(keys || [])])); }
    row('Name', c.name, ['contact.name']);
    row('Headline', (draft.headlines || []).map(function (h) { return h.text; }).join(' / '), (draft.headlines || []).map(function (h) { return h.id + ':text'; }));
    row('Contact', [c.email, c.phone, c.location].concat(c.links || []).filter(Boolean).join(' | '), ['contact.email', 'contact.phone', 'contact.location']);
    (draft.roles || []).forEach(function (r) {
      row('Role', (r.company || 'no employer') + ' — ' + (r.title || 'no title') + (r.start ? ', ' + r.start + '–' + (r.end || 'now') : '') +
        ' (' + (r.bullets || []).length + ((r.bullets || []).length === 1 ? ' bullet)' : ' bullets)'), [r.id + ':company', r.id + ':title', r.id + ':start', r.id + ':end']);
    });
    (draft.projects || []).forEach(function (x) { row('Project', x.name + ' (' + (x.bullets || []).length + ((x.bullets || []).length === 1 ? ' bullet)' : ' bullets)'), [x.id + ':name']); });
    (draft.education || []).forEach(function (e) { row('Education', [e.degree, e.school, e.location, e.status].filter(Boolean).join(', '), [e.id + ':degree', e.id + ':school', e.id + ':start']); });
    row('Skills', String((draft.skills || []).length));
    box.appendChild(el('ul', { 'class': 'merge-list' }, rows));
    const differ = how.disagree || [];
    if (differ.length) {
      box.appendChild(el('details', { 'class': 'fit-details', id: 'import-disagree', open: 'open' }, [
        el('summary', { text: differ.length + (differ.length === 1 ? ' place where' : ' places where') + ' your provider and the built-in reader read your files differently. Check ' + (differ.length === 1 ? 'it' : 'them') + ' before you confirm.' }),
        el('ul', { 'class': 'merge-list' }, differ.map(function (x) {
          return el('li', { 'class': 'disagree' }, [el('b', { text: x.field + ': ' }),
            el('span', { text: 'your provider: ' + (x.model || 'nothing') + '; the built-in reader: ' + (x.reader || 'nothing') }), x.key ? quote([x.key]) : null]);
        })),
        el('p', { 'class': 'muted', text: 'The draft above is your provider’s. Fix anything wrong under Profile after you confirm.' })
      ]));
    }
    const no = how.rejected || [];
    if (no.length) {
      box.appendChild(el('details', { 'class': 'fit-details', id: 'import-refused' }, [
        el('summary', { text: no.length + (no.length === 1 ? ' field was' : ' fields were') + ' left out because the check could not find them in your files' }),
        el('ul', { 'class': 'merge-list' }, no.map(function (x) { return el('li', {}, [el('b', { text: x.path + ': ' }), el('span', { text: x.reason })]); })),
        el('p', { 'class': 'muted', text: 'If something true of you is missing, add it by hand under Profile.' })
      ]));
    }
    if (how.retry && retry) {
      box.appendChild(el('p', { 'class': 'actions' }, [button(how.by === 'provider' ? 'Read again with my model' : 'Retry with my model', { id: 'import-retry', 'class': 'small' }, retry)]));
    }
    return box;
  }

  // ---- first run: one screen, then straight to the ranked list --------------------------------------

  function upload() {
    side.hidden = true;
    document.body.classList.add('bare');
    app.className = '';
    let draft = null, lost = [], reading = null, skipped = false, cli = null, srcInfo = null;
    const resumeState = el('span', { id: 'resume-state', role: 'status', 'class': 'muted', text: 'PDF, DOCX or text, and/or your LinkedIn data export (the zip, or its CSV files).' });
    const resumeErr = el('span', { 'class': 'inline-error', role: 'alert', hidden: 'hidden' });
    const input = el('input', { type: 'file', id: 'files', multiple: 'multiple', accept: '.pdf,.docx,.txt,.md,.markdown,.json,.csv,.zip', 'aria-label': 'Your resume', 'aria-describedby': 'resume-state' });
    const kw = el('textarea', { id: 'kw', rows: '3', placeholder: 'engineering manager\nstaff engineer' });
    const loc = el('input', { type: 'text', id: 'loc', autocomplete: 'off' });
    const remote = el('input', { type: 'checkbox', id: 'remote-ok' });
    remote.checked = true;
    const maxAge = el('input', { type: 'number', id: 'max-age', min: '1', max: '365', value: '14', inputmode: 'numeric' });
    const srcLine = el('p', { id: 'first-sources', 'class': 'muted', 'aria-busy': 'true', text: 'Checking which sources this version has…' });
    const cliRow = el('div', { id: 'first-clis', 'class': 'choices', role: 'group', 'aria-label': 'Model' }, [skeleton(1, 'Looking for claude and codex on this computer…')]);
    const goErr = el('p', { 'class': 'inline-error', role: 'alert', hidden: 'hidden' });
    const useModel = el('input', { type: 'checkbox', id: 'use-model', 'aria-describedby': 'use-model-note' });
    useModel.disabled = true;
    const useModelNote = el('span', { id: 'use-model-note', 'class': 'muted', text: ' ' + IMPORT_DISCLOSURE + ' Off: the built-in reader on this computer is used.' });
    const reviewBox = el('div', { id: 'import-review-host' });
    useModel.addEventListener('change', function () { if (input.files.length) readFiles(); });

    function plural(n, word) { return n + ' ' + word + (n === 1 ? '' : 's'); }
    function readFiles() {
      const picked = Array.prototype.slice.call(input.files);
      draft = null; lost = [];
      clearError(resumeErr);
      reviewBox.textContent = '';
      resumeState.className = 'muted';
      if (!picked.length) { resumeState.textContent = ''; return; }
      const byModel = useModel.checked && !useModel.disabled && cli;
      skipped = false;
      if (picked.some(function (f) { return f.size > MAX; })) { resumeState.textContent = ''; return showError(resumeErr, 'A file is larger than 10 MB. Try a smaller one.'); }
      resumeState.textContent = 'Reading ' + picked.map(function (f) { return f.name; }).join(', ') + (byModel ? ' with your provider; this can take a few minutes…' : '…');
      resumeState.setAttribute('aria-busy', 'true');
      const mine = reading = (async function () {
        const files = [];
        for (const f of picked) files.push({ filename: f.name, base64: toBase64(await f.arrayBuffer()) });
        let r = null;
        if (byModel) {   // the provider has to be saved before it can be asked
          const pr = await api('PUT', '/api/provider', { argv: byModel.argv });
          if (!pr.ok) r = { ok: false, body: { error: 'The model setting was not saved: ' + (pr.body.error || 'unknown reason') + ' Untick the box to use the built-in reader.' } };
        }
        if (!r) r = await readUpload(files, !!byModel);
        if (reading !== mine) return;
        reading = null;
        resumeState.removeAttribute('aria-busy');
        if (!r.ok) { resumeState.textContent = ''; return showError(resumeErr, r.body.error || 'That file could not be read.', readFiles); }
        draft = r.body; lost = L.reviewLines(draft.unplaced);
        resumeState.className = 'ok';
        const lg = draft.ledger || {};
        resumeState.textContent = '✓ ' + plural((draft.roles || []).length, 'role') + ' read, ' + plural((draft.skills || []).length, 'skill') +
          ((lg.claims || []).length || (lg.deny || []).length || (draft.deny || []).length
            ? ', ' + plural((lg.claims || []).length, 'claim') + ', ' + plural((lg.deny || []).length + (draft.deny || []).length, 'deny pattern') : '') +
          (lost.length ? '. ' + plural(lost.length, 'line') + ' could not be placed; you can place them afterwards under Profile.' : '.');
        (lg.refused || []).forEach(function (r) {   // a deny pattern kept as literal text: listed with its reason, never dropped
          resumeState.appendChild(el('span', { 'class': 'caution refused-pattern', text: ' Deny pattern ' + (r.id ? r.id + ' ' : '') + '"' + String(r.pattern || '') + '" is matched as literal text, not as a pattern: ' + String(r.reason || '') + '.' }));
        });
        if (!loc.value && draft.contact && draft.contact.location) loc.value = draft.contact.location;
        if (draft.import && (draft.import.by === 'provider' || draft.import.note)) reviewBox.appendChild(importReview(draft, function () { useModel.checked = true; readFiles(); }));
      })();
    }
    input.addEventListener('change', readFiles);
    const skipBtn = button('Skip, I will fill it in by hand', { id: 'skip', 'class': 'link' }, function () {
      skipped = true; draft = null; lost = []; reading = null; input.value = '';
      clearError(resumeErr);
      resumeState.removeAttribute('aria-busy');
      resumeState.className = 'muted';
      resumeState.textContent = 'No resume: you start with an empty profile and fill it in under Profile.';
    });

    function choice(label, note, value, usable) {
      const b = button(label, { 'class': 'choice', 'aria-pressed': 'false' }, function () {
        cli = value;
        useModel.disabled = !value;
        if (!value && useModel.checked) { useModel.checked = false; if (input.files.length) readFiles(); }
        Array.prototype.forEach.call(cliRow.querySelectorAll('button.choice'), function (x) { x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); });
      });
      if (note) b.appendChild(el('span', { 'class': 'choice-note', text: ' ' + note }));
      b.disabled = !usable;
      return b;
    }
    api('POST', '/api/provider/detect', {}).then(function (r) {
      cliRow.textContent = '';
      const found = r.ok ? r.body.clis : [];
      found.forEach(function (c) {
        const b = choice('Use ' + c.label, c.usable ? '✓ found' : (c.found ? 'found, but it did not run' : 'not found'), c, c.usable);
        b.setAttribute('data-cli', c.id);
        cliRow.appendChild(b);
      });
      const none = choice('Skip for now', '', null, true);
      none.id = 'cli-skip';
      cliRow.appendChild(none);
      const first = found.find(function (c) { return c.usable; });
      (first ? cliRow.querySelector('[data-cli="' + first.id + '"]') : none).click();
      if (!r.ok) cliRow.appendChild(el('span', { 'class': 'caution', text: ' Could not look for a CLI now. You can set one later with the gear in the sidebar.' }));
    });
    api('GET', '/api/settings/sources').then(function (r) {
      srcLine.removeAttribute('aria-busy');
      srcInfo = r.ok ? L.readSources(r.body) : null;
      const kws = srcInfo ? srcInfo.sources.filter(function (s) { return !s.is_board; }) : [];
      srcLine.textContent = kws.length
        ? kws.map(function (s) { return s.source; }).join(' · ') + ' search by your keywords. Change them later in Sources.'
        : 'Enable a scraper in Modules to search by keyword. After this step, add company boards in Sources or paste a posting with + Add. Your keywords and max age are kept as the list’s default filter.';
    });

    const goBtn = button('Find jobs', { id: 'extract', 'class': 'primary big' }, function () {
      const search = { keywords: L.splitList(kw.value), location: loc.value.trim(), remote: remote.checked, max_age_days: parseInt(maxAge.value, 10) > 0 ? parseInt(maxAge.value, 10) : null };
      action(goBtn, { busy: 'Setting up…', timeout: 90000, host: goErr,
        run: async function () {
          if (reading) await reading;
          if (!draft && !skipped) return { ok: false, body: { error: 'Choose your resume first, or press Skip to fill your profile in by hand.' } };
          const p = draft ? JSON.parse(JSON.stringify(draft)) : emptyProfile();
          delete p.unplaced; delete p.import;
          const base = emptyProfile().preferences;
          Object.keys(p.preferences || {}).forEach(function (k) { base[k] = p.preferences[k]; });
          p.preferences = base;
          if (search.location) {
            if (!p.contact.location) p.contact.location = search.location;
            if (!base.home_location.city) base.home_location.city = search.location;
            if (base.locations.indexOf(search.location) < 0) base.locations.push(search.location);
          }
          if (search.remote && !base.locations.some(function (x) { return /^remote$/i.test(x); })) base.locations.push('Remote');
          if (cli) {
            const pr = await api('PUT', '/api/provider', { argv: cli.argv });
            if (!pr.ok) return { ok: false, body: { error: 'The model setting was not saved: ' + (pr.body.error || 'unknown reason') + ' Choose Skip for now and set it later with the gear.' } };
          }
          const r = await post('/api/onboarding/confirm', p);
          if (!r.ok) return { ok: false, body: { error: (r.body.error || 'Could not save.') + (r.body.errors ? ' ' + r.body.errors.map(function (e) { return e.path + ' ' + e.message; }).join(' ') : '') } };
          delete p.ledger;   // claims and deny patterns went to claims.json with the confirm; never part of the profile
          delete p.bank_import;   // the staged bullet bank was kept by the confirm; never part of the profile
          await setUnplaced(lost);
          return { ok: true, body: { profile: p, revision: r.body.revision || '' } };
        },
        done: function (b) {
          store.set('jobkit-search', search);
          store.set('jobkit-filters-default', L.cleanFilters({ keywords: search.keywords, maxAgeDays: search.max_age_days }));
          store.drop(LIST_KEY); store.drop('jobkit-last-visit');
          state.profile = b.profile;
          state.profileRev = b.revision;   // a Profile save sends it back (PUT /api/profile)
          state.firstRun = true;
          if (srcInfo && srcInfo.wrapped && srcInfo.keywords) state.pendingSearch = search;
          enterApp();
          go('new');
        } });
    });

    show(
      el('div', { 'class': 'first-run' }, [
        el('h1', { 'data-screen': 'onboarding', text: 'Find jobs that fit you' }),
        el('a', { href: '#/settings', text: 'Preview resume designs with sample content' }),
        el('p', { 'class': 'lede', text: 'Everything stays on this computer. One screen, then your ranked list.' }),
        el('p', { 'class': 'muted', text: 'After setup, open Sources → Import history to bring in applications, interviews and answers.' }),
        el('ol', { 'class': 'steps' }, [
          el('li', {}, [el('h2', { text: 'Your resume' }), el('p', {}, [input, ' ', resumeState, resumeErr]), el('p', {}, [el('label', {}, [useModel, ' Read it with my model instead.']), useModelNote]), reviewBox, el('p', {}, [skipBtn])]),
          el('li', {}, [el('h2', { text: 'What you search for' }),
            el('div', { 'class': 'two' }, [
              el('label', { 'class': 'field' }, [el('span', { text: 'Keywords, one per line' }), kw]),
              el('div', {}, [
                el('label', { 'class': 'field' }, [el('span', { text: 'Location' }), loc]),
                el('label', { 'class': 'check' }, [remote, el('span', { text: ' Remote is fine' })]),
                el('label', { 'class': 'field narrow' }, [el('span', { text: 'Max age of a posting, in days' }), maxAge])])])]),
          el('li', {}, [el('h2', { text: 'Sources' }), srcLine]),
          el('li', {}, [el('h2', { text: 'Model' }), cliRow,
            el('p', { 'class': 'muted', text: 'Uses your own logged-in CLI: Claude Code with its tools off, Codex in its read-only sandbox. No keys. Only needed for tailoring; you can skip it.' })])
        ]),
        el('p', { 'class': 'go' }, [goBtn]), goErr
      ])
    );
  }

  function enterApp() {
    document.body.classList.remove('bare');
    side.hidden = false;
    restoreSavedList();
    paintShell();
    loadProvider();
    loadList();
  }

  (function theme() {
    const btn = document.getElementById('theme');
    const root = document.documentElement;
    try { const t = localStorage.getItem('theme'); if (t) root.setAttribute('data-theme', t); } catch (e) { /* storage blocked */ }
    if (!btn) return;
    btn.addEventListener('click', function () {
      const cur = root.getAttribute('data-theme') || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
      const next = cur === 'dark' ? 'light' : 'dark';
      root.setAttribute('data-theme', next);
      try { localStorage.setItem('theme', next); } catch (e) { /* storage blocked */ }
    });
  })();

  async function tokenAccepted(t) {
    try { return (await fetch('/api/provider', { headers: { 'X-Jobkit-Token': t } })).status !== 401; } catch (e) { return null; }
  }

  function askToken(done, note) {
    side.hidden = true;
    document.body.classList.add('bare');
    const field = el('input', { type: 'password', id: 'access-token', autocomplete: 'off', spellcheck: 'false' });
    const msg = el('p', { id: 'token-msg', role: 'alert', 'class': note ? 'caution' : 'muted', text: note || '' });
    async function submit() {
      const t = field.value;
      msg.className = 'muted';
      if (!t) { msg.className = 'caution'; msg.textContent = 'Type the access token first.'; return; }
      const ok = await tokenAccepted(t);
      if (ok === null) { msg.className = 'caution'; msg.textContent = 'Could not reach the app. Check that it is still running, then try again.'; return; }
      if (!ok) { msg.className = 'caution'; msg.textContent = 'That token was not accepted. Check it and try again.'; field.value = ''; field.focus(); return; }
      TOKEN = t;
      try { sessionStorage.setItem('jobkit-token', t); } catch (e) { /* storage blocked */ }
      done();
    }
    field.addEventListener('keydown', function (ev) { if (ev.key === 'Enter') submit(); });
    show(
      el('h1', { 'data-screen': 'token', text: 'Enter the access token' }),
      el('p', { text: 'This app is served on the network. Type the access token the person who started it set. It is kept for this browser tab only.' }),
      el('label', { 'class': 'field' }, [el('span', { text: 'Access token' }), field]),
      el('p', {}, [el('button', { type: 'button', id: 'token-go', text: 'Continue', onclick: submit })]),
      msg
    );
    field.focus();
  }

  async function start() {
    let h = null;
    try { h = await (await fetch('/api/health')).json(); } catch (e) { /* shown below */ }
    if (!h) return show(el('h1', { text: 'Welcome' }), errorBox('Could not reach the app. Check that it is still running, then reload.', function () { location.reload(); }));
    if (!(tokenMeta && tokenMeta.getAttribute('content'))) {
      // no token in the page: use the one kept for this tab if the server accepts it, else ask
      if (!TOKEN || (await tokenAccepted(TOKEN)) === false) {
        try { sessionStorage.removeItem('jobkit-token'); } catch (e) { /* storage blocked */ }
        TOKEN = '';
        return askToken(start);
      }
    }
    if (!h.profile) { setupReady = true; return render(); }
    const r = await api('GET', '/api/profile');
    if (!r.ok) return show(el('h1', { text: 'Welcome' }), errorBox((r.body.error || 'Could not load your profile.') + ' Fix profile.json in the data folder, then reload.', function () { location.reload(); }));
    state.profile = r.body;
    state.profileRev = r.revision;
    await loadReview();
    enterApp();
    render();
  }

  route('provider', providerScreen);
  route('applications', applicationsScreen);
  route('modules', modulesScreen);
  route('mail', mailScreen);

  /** "Make this a bullet": an answer is evidence and never prints by itself. This drafts one bullet from it (the
      answer's own words, or the provider's tighter wording when it passes the fact guard), lets the person edit it
      and choose the job or project, and adds it only on confirm. The one path for every loop (core/answer_bullets.py).
      a: {id, text}; places: [{id, label}]; done(body) after confirm. Every text is set with textContent. */
  function makeBullet(a, places, done) {
    const box = el('div', { 'class': 'make-bullet', 'data-answer': a.id });
    const msg = el('p', { 'class': 'inline-error', role: 'alert', hidden: 'hidden' });
    const start = button('Make this a bullet', { 'class': 'small make-bullet-start' }, function () {
      action(start, { busy: 'Drafting…', host: msg, timeout: 120000,
        run: function (sig) { return api('POST', '/api/answers/' + encodeURIComponent(a.id) + '/bullet-draft', {}, sig); },
        done: function (d) {
          box.textContent = '';
          const ta = el('textarea', { rows: '2', 'class': 'make-bullet-text', maxlength: '300', 'aria-label': 'The bullet, in your words' });
          ta.value = d.text;
          const sel = el('select', { 'class': 'make-bullet-place', 'aria-label': 'Which job or project it goes under' },
            [el('option', { value: '', text: 'Choose the job or project' })].concat((places || []).map(function (p) { return el('option', { value: p.id, text: p.label }); })));
          sel.value = d.target || '';
          const ok = button('Confirm: add this bullet', { 'class': 'primary small make-bullet-confirm' }, function () {
            action(ok, { busy: 'Adding…', host: msg,
              run: function (sig) { return api('POST', '/api/answers/' + encodeURIComponent(a.id) + '/bullet', { text: ta.value, entry_id: sel.value }, sig); },
              done: function (b) { announce('Bullet added to your profile.'); done(b); } });
          });
          box.appendChild(el('p', { 'class': 'muted', text: d.by === 'provider' ? 'Drafted by your provider from your answer. Edit it, then confirm.'
            : 'Your answer as one bullet. Edit it, then confirm.' + (d.fallback ? ' (The provider\'s wording was not used: ' + d.fallback + '.)' : '') }));
          box.appendChild(ta); box.appendChild(sel);
          box.appendChild(el('p', { 'class': 'actions' }, [ok, button('Cancel', { 'class': 'small' }, function () { box.textContent = ''; box.appendChild(start); box.appendChild(msg); })]));
          box.appendChild(msg);
        } });
    });
    box.appendChild(start); box.appendChild(msg);
    return box;
  }

  JK.makeBullet = makeBullet;
  JK.el = el; JK.show = show; JK.field = field; JK.api = api; JK.post = post; JK.action = action; JK.button = button;
  JK.skeleton = skeleton; JK.errorBox = errorBox; JK.showError = showError; JK.clearError = clearError; JK.announce = announce;
  JK.store = store; JK.route = route; JK.go = go; JK.on = on; JK.emit = emit; JK.loadList = loadList; JK.rowById = rowById;
  JK.counts = counts; JK.paintShell = paintShell; JK.loadProvider = loadProvider; JK.providerLabel = providerLabel; JK.tags = tags;
  JK.showExport = showExport; JK.markAppliedBox = markAppliedBox; JK.fitPanel = fitPanel; JK.toBase64 = toBase64;
  JK.unplaced = unplaced; JK.setUnplaced = setUnplaced; JK.saveReview = saveReview; JK.loadReview = loadReview; JK.MAX_UPLOAD = MAX; JK.main = app;
  JK.readUpload = readUpload; JK.importReview = importReview; JK.IMPORT_DISCLOSURE = IMPORT_DISCLOSURE; JK.IMPORT_WAIT = IMPORT_WAIT;

  document.addEventListener('DOMContentLoaded', start);
})();

// Public template reads are separate from the token-bearing local API.
window.JK.readTemplate = async function (source) {
  const cap = 16384;
  const decode = bytes => new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  if (source instanceof File) {
    if (source.size > cap) throw Error('Choose a JSON file up to 16 KiB.');
    return decode(await source.arrayBuffer());
  }
  const url = new URL(source);
  if (url.protocol !== 'https:' || url.port || url.username || url.password ||
      url.search || url.hash || !url.pathname.endsWith('.json') ||
      !/^[a-z0-9.-]+\.[a-z]{2,}$/.test(url.hostname) || /\.(local|localhost|internal)$/.test(url.hostname)) {
    throw Error('Use a public HTTPS .json address without credentials or query parameters.');
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const r = await fetch(url, { credentials: 'omit', redirect: 'error', referrerPolicy: 'no-referrer',
      cache: 'no-store', signal: controller.signal });
    if (!r.ok || !r.body) throw Error('Could not read that public template.');
    const reader = r.body.getReader(), bytes = new Uint8Array(cap);
    let length = 0;
    for (;;) {
      const part = await reader.read();
      if (part.done) return decode(bytes.subarray(0, length));
      if (length + part.value.length > cap) throw Error('Template exceeds 16 KiB.');
      bytes.set(part.value, length);
      length += part.value.length;
    }
  } finally {
    clearTimeout(timer);
    controller.abort();
  }
};
