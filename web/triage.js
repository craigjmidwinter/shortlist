/* Home: the ranked list and the selected posting side by side. Keys j/k p x o u. Filters narrow, never re-rank.
   Pick and tailor is one action whose every state shows on the row. Rows are updated in place by id. */
(function () {
  'use strict';
  const JK = window.JK, L = JK.lib, el = JK.el, api = JK.api, button = JK.button, store = JK.store;
  const state = JK.state, ui = state.ui, list = state.list;
  const FILTER_KEY = 'jobkit-filters-default', VISIT_KEY = 'jobkit-last-visit';
  const UNDO_MS = 10000, TAILOR_TIMEOUT = 150000;
  const enc = encodeURIComponent;

  state.filters = null;      // the filters in use; start from the saved default
  state.sort = 'fit';
  state.selected = '';
  state.checked = {};
  state.sticky = {};         // rows acted on in this visit stay where they are until the screen is left
  state.postings = { byId: null, loading: null, error: '' };

  function savedDefault() { return L.cleanFilters(store.get(FILTER_KEY, null)); }
  function sameFilters(a, b) { return JSON.stringify(Object.assign({}, a, { q: '' })) === JSON.stringify(Object.assign({}, b, { q: '' })); }

  /** The stored postings (with their text), fetched once and kept for the selected-posting pane. */
  JK.loadPostings = function (force) {
    const ps = state.postings;
    if (ps.loading) return ps.loading;
    if (ps.byId && !force) return Promise.resolve(true);
    ps.loading = api('GET', '/api/postings').then(function (r) {
      ps.loading = null;
      if (!r.ok || !Array.isArray(r.body)) { ps.error = (r.body && r.body.error) || 'Could not load the posting text.'; return false; }
      ps.error = ''; ps.byId = {}; ps.all = r.body;
      r.body.forEach(function (p) { ps.byId[p.id] = p; });
      return true;
    });
    return ps.loading;
  };

  // ---- pick, tailor, skip, undo: one state per row, always visible --------------------------------

  function call(method, url, ms) {
    const ctl = typeof AbortController === 'function' ? new AbortController() : null;
    return L.runAction({ timeoutMs: ms || 15000, onTimeout: function () { if (ctl) ctl.abort(); },
      run: function () { return api(method, url, {}, ctl ? ctl.signal : undefined); } });
  }
  function setUi(id, o) {
    const old = ui[id];
    if (old && old.timer) { clearTimeout(old.timer); clearInterval(old.tick); }
    if (o) ui[id] = o; else delete ui[id];
    JK.emit('row:' + id);
    JK.emit('rows');
  }
  function busy(id) { const u = ui[id]; return !!u && /^(picking|tailoring|skipping|undoing)$/.test(u.phase); }
  function providerOff() { const p = state.provider; return !p || !p.kind || p.kind === 'off'; }

  async function tailor(row) {
    const id = row.posting_id;
    if (providerOff()) return setUi(id, { phase: 'no-provider' });
    setUi(id, { phase: 'tailoring' });
    const r = await call('POST', '/api/postings/' + enc(id) + '/tailor', TAILOR_TIMEOUT);
    if (r.ok) { setUi(id, { phase: 'tailored' }); JK.announce('Tailored: ' + row.title); }
    else if (/no provider/i.test(r.value)) setUi(id, { phase: 'no-provider' });
    else setUi(id, { phase: 'tailor-error', msg: r.value });
  }
  /** Pick and tailor: the row moves to My picks from the reply (no list reload), then tailoring starts at once. */
  async function pick(row) {
    const id = row.posting_id;
    if (busy(id) || row.state === 'picked') return;
    state.sticky[id] = 1;
    setUi(id, { phase: 'picking' });
    const r = await call('POST', '/api/picks/' + enc(id) + '/pick');
    if (!r.ok) return setUi(id, { phase: 'pick-error', msg: r.value });
    row.state = r.value.state || 'picked';
    JK.paintShell();
    JK.announce('Picked: ' + row.title);
    return tailor(row);
  }
  function endUndo(id) {
    delete state.sticky[id];
    delete state.checked[id];
    setUi(id, null);
    JK.emit('relist');
  }
  function holdForUndo(id, was) {
    const until = Date.now() + UNDO_MS;
    const o = { phase: 'skipped', was: was, until: until };
    o.timer = setTimeout(function () { endUndo(id); }, UNDO_MS);
    o.tick = setInterval(function () { JK.emit('row:' + id); }, 1000);
    setUi(id, o);
  }
  async function skip(row) {
    const id = row.posting_id;
    if (busy(id) || row.state === 'skipped') return false;
    state.sticky[id] = 1;
    const was = row.state;
    setUi(id, { phase: 'skipping' });
    const r = await call('POST', '/api/picks/' + enc(id) + '/skip');
    if (!r.ok) { setUi(id, { phase: 'skip-error', msg: r.value }); return false; }
    row.state = r.value.state || 'skipped';
    state.lastSkipped = [id];
    JK.paintShell();
    holdForUndo(id, was);
    JK.announce('Skipped: ' + row.title + '. Press u to undo.');
    return true;
  }
  async function undo(row) {
    const id = row.posting_id, u = ui[id];
    if (!u || (u.phase !== 'skipped' && u.phase !== 'undo-error')) return false;
    setUi(id, { phase: 'undoing' });
    const r = await call('POST', '/api/picks/' + enc(id) + '/unskip');
    if (!r.ok) { setUi(id, { phase: 'undo-error', msg: r.value }); return false; }
    row.state = r.value.state || 'new';
    setUi(id, null);
    JK.paintShell();
    JK.announce('Restored: ' + row.title);
    return true;
  }
  JK.rowOps = { pick: pick, tailor: tailor, skip: skip, undo: undo, setUi: setUi, busy: busy };

  /** The words and buttons for a row's state. Used by the row and by the selected-posting pane. */
  function statusNodes(row, where) {
    const id = row.posting_id, u = ui[id];
    const open = function () { return el('a', { href: '#/pick/' + enc(id), 'class': 'open-pick', text: 'Open' }); };
    const retry = function (fn) { return button('Retry', { 'class': 'retry small' }, function (ev) { ev.stopPropagation(); fn(row); }); };
    if (!u) {
      if (row.state === 'picked') return { kind: 'ok', nodes: [el('span', { text: 'Picked · ' }), open()] };
      if (row.state === 'skipped') return { kind: 'muted', nodes: [el('span', { text: 'Skipped ' }), button('Restore', { 'class': 'small restore' }, function (ev) {
        ev.stopPropagation(); state.sticky[id] = 1; ui[id] = { phase: 'skipped', was: 'new' }; undo(row); })] };
      return null;
    }
    switch (u.phase) {
      case 'picking': return { kind: 'busy', nodes: [el('span', { text: 'Picking…' })] };
      case 'tailoring': return { kind: 'busy', nodes: [el('span', { text: 'Picked · tailoring… this can take a minute' })] };
      case 'tailored': return { kind: 'ok', nodes: [el('span', { text: 'Picked · tailored · ' }), open()] };
      case 'no-provider': return { kind: 'caution', nodes: [el('span', { text: 'Picked · not tailored: no provider is set. ' }), el('a', { href: '#/provider', text: 'Set one' }), el('span', { text: ' · ' }), open()] };
      case 'pick-error': return { kind: 'error', nodes: [el('span', { 'class': 'reason', text: 'Not picked: ' + u.msg }), retry(function (r) { setUi(id, null); pick(r); })] };
      case 'tailor-error': return { kind: 'error', nodes: [el('span', { 'class': 'reason', text: 'Picked, but tailoring failed: ' + u.msg }), retry(tailor), open()] };
      case 'skipping': return { kind: 'busy', nodes: [el('span', { text: 'Skipping…' })] };
      case 'skipped': {
        const left = u.until ? Math.max(0, Math.ceil((u.until - Date.now()) / 1000)) : 0;
        return { kind: 'muted', nodes: [el('span', { text: 'Skipped. ' }), button('Undo' + (left ? ' (' + left + ' s)' : ''), { 'class': 'small undo', 'data-key': where === 'detail' ? 'u' : '' }, function (ev) { ev.stopPropagation(); undo(row); })] };
      }
      case 'undoing': return { kind: 'busy', nodes: [el('span', { text: 'Restoring…' })] };
      case 'skip-error': return { kind: 'error', nodes: [el('span', { 'class': 'reason', text: 'Not skipped: ' + u.msg }), retry(function (r) { setUi(id, null); skip(r); })] };
      case 'undo-error': return { kind: 'error', nodes: [el('span', { 'class': 'reason', text: 'Not restored: ' + u.msg }), retry(undo)] };
    }
    return null;
  }
  function paintStatus(host, row, where) {
    const s = statusNodes(row, where);
    const kind = s ? s.kind : '';
    // an Undo countdown repaints every second: keep the same button so focus stays on it
    if (s && kind === 'muted' && host.getAttribute('data-kind') === 'muted' && host.querySelector('.undo') && s.nodes[1] && s.nodes[1].classList.contains('undo')) {
      host.querySelector('.undo').textContent = s.nodes[1].textContent;
      return;
    }
    host.textContent = '';
    host.setAttribute('data-kind', kind);
    host.setAttribute('role', kind === 'error' ? 'alert' : 'status');
    if (kind === 'busy') host.setAttribute('aria-busy', 'true'); else host.removeAttribute('aria-busy');
    host.hidden = !s;
    if (s) s.nodes.forEach(function (n) { host.appendChild(n); });
  }
  JK.paintRowStatus = paintStatus;

  // ---- the screen ---------------------------------------------------------------------------------

  function triage() {
    const app = JK.main;
    app.className = 'wide triage';
    if (!state.filters) state.filters = savedDefault();
    const f = state.filters;
    f.q = state.query || '';
    if (state.visitPrev === undefined) { state.visitPrev = store.get(VISIT_KEY, null); store.set(VISIT_KEY, Date.now()); }
    const nodes = {};
    let visible = [], detailKey = '', offs = [];
    const prefs = (state.profile && state.profile.preferences) || {};
    const home = prefs.home_location || {};
    const hasHome = !!(String(home.city || '').trim() || String(home.city_pattern || '').trim());

    const count = el('span', { id: 'list-count', 'class': 'muted' });
    const sort = el('select', { id: 'sort', 'aria-label': 'Sort the list' }, [el('option', { value: 'fit', text: 'Best fit first' }), el('option', { value: 'newest', text: 'Newest first' })]);
    sort.value = state.sort;
    sort.addEventListener('change', function () { state.sort = sort.value; renderRows(); });
    const status = el('p', { id: 'list-status', 'class': 'muted', role: 'status' });
    const alertBox = el('div', { id: 'list-alert' });
    const rows = el('ul', { id: 'rows', 'class': 'rows', 'aria-label': 'Postings, best fit first' });
    const empty = el('div', { id: 'list-empty', 'class': 'empty', hidden: 'hidden' });
    const scroll = el('div', { id: 'list-scroll', 'class': 'listscroll' }, [rows, empty]);
    const detail = el('section', { id: 'detail', 'class': 'detailpane', 'aria-label': 'Selected posting', tabindex: '-1' });
    const bulkBtn = button('Skip selected', { id: 'skip-selected', disabled: 'disabled' }, bulkSkip);
    const bulkNote = el('span', { id: 'bulk-note', role: 'status', 'class': 'muted' });
    const addBtn = button('+ Add', { id: 'add-open', title: 'Add a posting: paste its text or a link' }, openAdd);
    const banner = el('div', { id: 'profile-banner' });

    // -- filters --
    const controls = [];   // functions that repaint a control from the filters and the live counts
    function changed() { renderRows(); }
    function toggle(label, isOn, flip, countOf, extra) {
      const b = button(label, Object.assign({ 'class': 'chip', 'aria-pressed': 'false' }, extra || {}), function () { flip(); changed(); });
      controls.push(function (c) {
        b.setAttribute('aria-pressed', isOn() ? 'true' : 'false');
        const n = countOf && c.known ? countOf(c) : null;
        b.textContent = label + (n === null || n === undefined ? '' : ' ' + n);
      });
      return b;
    }
    function inList(arr, v) { return arr.indexOf(v) >= 0; }
    function flipIn(key, v) { return function () { f[key] = inList(f[key], v) ? f[key].filter(function (x) { return x !== v; }) : f[key].concat([v]); }; }
    const quick = el('div', { 'class': 'chips', role: 'group', 'aria-label': 'Work arrangement' }, L.MODES.map(function (m) {
      return toggle(L.MODE_LABEL[m], function () { return inList(f.modes, m); }, flipIn('modes', m), function (c) { return c.modes[m] || 0; }, { 'data-filter': 'mode-' + m });
    }));
    const near = toggle('Near me', function () { return f.nearMe; }, function () { f.nearMe = !f.nearMe; }, function (c) { return c.nearMe; }, { 'data-filter': 'near' });
    if (!hasHome) { near.disabled = true; near.title = 'Set your home area under Profile, Search preferences, to use Near me.'; }
    quick.appendChild(near);
    const age = el('select', { id: 'f-age', 'aria-label': 'Posted within' }, [['', 'Any age']].concat([1, 3, 7, 14, 30, 60].map(function (n) { return [String(n), 'Last ' + n + (n === 1 ? ' day' : ' days')]; })).map(function (o) { return el('option', { value: o[0], text: o[1] }); }));
    age.addEventListener('change', function () { f.maxAgeDays = age.value ? parseInt(age.value, 10) : null; changed(); });
    controls.push(function () {
      const v = f.maxAgeDays === null ? '' : String(f.maxAgeDays);
      if (v && !Array.prototype.some.call(age.options, function (o) { return o.value === v; })) age.appendChild(el('option', { value: v, text: 'Last ' + v + ' days' }));
      age.value = v;
    });
    quick.appendChild(age);

    function textFilter(id, label, get, set, hint) {
      const input = el('input', { type: 'text', id: id, autocomplete: 'off' });
      input.addEventListener('input', function () { set(input.value); changed(); });
      controls.push(function () { if (document.activeElement !== input) input.value = get(); });
      return el('label', { 'class': 'field' }, [el('span', { text: label }), input, hint ? el('small', { 'class': 'muted', text: hint }) : null]);
    }
    const salary = el('input', { type: 'number', id: 'f-salary', min: '0', step: '1000', inputmode: 'numeric', placeholder: prefs.comp_floor ? String(prefs.comp_floor) : '' });
    salary.addEventListener('input', function () { const n = parseFloat(salary.value); f.salaryFloor = n > 0 ? n : null; changed(); });
    controls.push(function () { if (document.activeElement !== salary) salary.value = f.salaryFloor === null ? '' : String(f.salaryFloor); });
    const useFloor = prefs.comp_floor ? button('Use my floor (' + L.money(prefs.comp_floor, prefs.comp_currency) + ')', { 'class': 'small', id: 'f-salary-mine' }, function () { f.salaryFloor = prefs.comp_floor; changed(); }) : null;
    const hideNo = el('input', { type: 'checkbox', id: 'f-hide-nosalary' });
    hideNo.addEventListener('change', function () { f.hideNoSalary = hideNo.checked; changed(); });
    const hideNoLabel = el('span');
    controls.push(function (c) { hideNo.checked = f.hideNoSalary; hideNoLabel.textContent = ' Hide postings with no salary stated' + (c.known ? ' (' + c.noSalary + ')' : ''); });
    const famBox = el('div', { 'class': 'chips', role: 'group', 'aria-label': 'Role family' });
    const srcBox = el('div', { 'class': 'chips', role: 'group', 'aria-label': 'Source' });
    function facetChips(box, key, countKey, name, label) {
      label = label || String;
      const made = {};
      controls.push(function (c) {
        const opts = Object.keys(c[countKey]).concat(f[key]).filter(function (k, i, a) { return a.indexOf(k) === i; }).sort();
        opts.forEach(function (k) {
          if (!made[k]) {
            made[k] = button(label(k), { 'class': 'chip', 'aria-pressed': 'false', 'data-filter': name + '-' + k }, function () { flipIn(key, k)(); changed(); });
            box.appendChild(made[k]);
          }
          made[k].setAttribute('aria-pressed', inList(f[key], k) ? 'true' : 'false');
          made[k].textContent = label(k) + (c.known ? ' ' + (c[countKey][k] || 0) : '');
        });
        box.hidden = !opts.length;
      });
    }
    facetChips(famBox, 'families', 'families', 'family', L.familyLabel);
    facetChips(srcBox, 'sources', 'sources', 'source');
    const familyCount = el('span');
    const showBelow = el('input', { type: 'checkbox' });
    showBelow.addEventListener('change', function () { f.showBelow = showBelow.checked; changed(); });
    controls.push(function () { showBelow.checked = f.showBelow; });
    const showSkipped = el('input', { type: 'checkbox', id: 'show-skipped' });
    showSkipped.addEventListener('change', function () { f.showSkipped = showSkipped.checked; changed(); });
    controls.push(function () { showSkipped.checked = f.showSkipped; });
    const moreSum = el('summary', { text: 'More filters' });
    const more = el('details', { id: 'more-filters', 'class': 'more-filters' }, [moreSum, el('div', { 'class': 'more-grid' }, [
      textFilter('f-location', 'Location contains', function () { return f.location; }, function (v) { f.location = v; }),
      el('div', { 'class': 'field' }, [el('label', { 'for': 'f-salary' }, [el('span', { text: 'Salary at least' + (prefs.comp_currency ? ' (' + prefs.comp_currency + ')' : '') })]), salary, useFloor]),
      el('label', { 'class': 'check wide' }, [hideNo, hideNoLabel]),
      el('div', { 'class': 'field wide' }, [el('span', { text: 'Role family' }), famBox]),
      el('div', { 'class': 'field wide' }, [el('span', { text: 'Source' }), srcBox]),
      textFilter('f-only', 'Only these companies', function () { return f.companiesOnly.join(', '); }, function (v) { f.companiesOnly = L.splitList(v); }, 'Names separated by commas'),
      textFilter('f-hide', 'Hide these companies', function () { return f.companiesHide.join(', '); }, function (v) { f.companiesHide = L.splitList(v); }, 'Names separated by commas'),
      textFilter('f-keywords', 'Keywords (any of)', function () { return f.keywords.join(', '); }, function (v) { f.keywords = L.splitList(v); }, 'Matched in the title and the requirements'),
      el('label', { 'class': 'check wide' }, [showBelow, el('span', { text: ' Include jobs outside my role family or below my seniority or pay floor' }), familyCount]),
      el('label', { 'class': 'check wide' }, [showSkipped, el('span', { text: ' Show skipped postings' })])
    ])]);
    more.open = store.get('jobkit-filters-open', false) === true;
    more.addEventListener('toggle', function () { store.set('jobkit-filters-open', more.open); });
    const shown = el('span', { id: 'filter-count', role: 'status' });
    const clearBtn = button('Clear ✕', { id: 'f-clear', 'class': 'small', 'aria-label': 'Clear all filters' }, function () {
      const keep = f.q; Object.assign(f, L.defaultFilters()); f.q = keep; changed();
    });
    const saveNote = el('span', { 'class': 'muted', role: 'status' });
    const saveBtn = button('Save as my default', { id: 'f-save', 'class': 'small' }, function () {
      const ok = store.set(FILTER_KEY, Object.assign({}, f, { q: '' }));
      saveNote.textContent = ok ? ' Saved.' : ' Could not save in this browser.';
      paintControls();
    });
    const resetBtn = button('Back to my default', { id: 'f-reset', 'class': 'small' }, function () {
      const keep = f.q; Object.assign(f, savedDefault()); f.q = keep; saveNote.textContent = ''; changed();
    });
    const filterBar = el('div', { id: 'filters', 'class': 'filters', role: 'search', 'aria-label': 'Filters' }, [quick, more, el('p', { 'class': 'filterfoot' }, [shown, clearBtn, saveBtn, resetBtn, saveNote])]);
    function paintControls() {
      const pool = poolRows();
      const c = L.facetCounts(pool, f, { now: Date.now() });
      c.known = list.loaded || list.fromSaved;
      controls.forEach(function (fn) { fn(c); });
      const n = L.activeCount(f);
      moreSum.textContent = 'More filters' + (n ? ' (' + n + ' on)' : '');
      shown.textContent = c.known && (n || f.q || c.shown < c.total) ? c.shown + ' of ' + c.total + ' shown' : '';
      clearBtn.hidden = !n;
      const dirty = !sameFilters(f, savedDefault());
      saveBtn.hidden = !dirty; resetBtn.hidden = !dirty;
      return c;
    }

    // -- rows --
    function poolRows() {
      return list.rows.filter(function (r) {
        if (state.sticky[r.posting_id]) return true;
        if (r.state === 'picked') return false;
        return r.state !== 'skipped' || f.showSkipped;
      });
    }
    function makeRow(row) {
      const id = row.posting_id;
      const check = el('input', { type: 'checkbox', 'class': 'rowcheck' });
      check.addEventListener('change', function () { if (check.checked) state.checked[id] = 1; else delete state.checked[id]; paintBulk(); });
      const company = el('span', { 'class': 'company' }), title = el('span', { 'class': 'title' }), meta = el('span', { 'class': 'meta' }), badges = el('span', { 'class': 'badges' });
      const mainBtn = el('button', { type: 'button', 'class': 'rowmain' }, [company, title, meta, badges]);
      mainBtn.addEventListener('click', function () { choose(id, false); });
      const st = el('div', { 'class': 'rowstatus', hidden: 'hidden' });
      const li = el('li', { 'class': 'row', 'data-id': id }, [check, mainBtn, st]);
      const n = { li: li, check: check, company: company, title: title, meta: meta, badges: badges, st: st, main: mainBtn, sig: '' };
      n.off = JK.on('row:' + id, function () { const r = JK.rowById(id); if (r) paintRow(n, r); if (state.selected === id) paintDetail(true); });
      return n;
    }
    function paintRow(n, row) {
      const id = row.posting_id;
      const days = L.ageDays(row, Date.now());
      const sig = [row.company, row.title, row.score, days, row.state, (row.work_mode || {}).label, f.salaryFloor !== null || f.hideNoSalary, L.salaryOf(row)].join('|');
      if (sig !== n.sig) {
        n.sig = sig;
        n.company.textContent = row.company || 'Unknown company';
        n.title.textContent = row.title || 'Untitled posting';
        n.meta.textContent = [L.ageLabel(days), 'fit ' + row.score].filter(Boolean).join(' · ');
        n.check.setAttribute('aria-label', 'Select ' + (row.title || 'posting') + ' at ' + (row.company || 'unknown company'));
        n.badges.textContent = '';
        const wm = row.work_mode || {};
        if (wm.label && wm.mode !== 'unknown') n.badges.appendChild(el('span', { 'class': 'badge mode', text: wm.label }));
        if (wm.mode === 'unknown' && row.work_mode && row.work_mode.local) n.badges.appendChild(el('span', { 'class': 'badge mode', text: 'local' }));
        const pay = L.salaryOf(row);
        if (pay !== null) n.badges.appendChild(el('span', { 'class': 'badge pay', text: L.money(pay, '') }));
        else if (f.salaryFloor !== null) n.badges.appendChild(el('span', { 'class': 'badge nosalary', text: 'no salary stated' }));
      }
      n.li.setAttribute('data-state', row.state);
      n.check.checked = !!state.checked[id];
      n.check.disabled = row.state !== 'new' || JK.rowOps.busy(id);
      if (state.selected === id) { n.li.classList.add('selected'); n.main.setAttribute('aria-current', 'true'); }
      else { n.li.classList.remove('selected'); n.main.removeAttribute('aria-current'); }
      paintStatus(n.st, row, 'row');
    }
    const bandNew = el('li', { 'class': 'band', 'data-band': 'new' }), bandOld = el('li', { 'class': 'band', 'data-band': 'earlier', text: 'Earlier' });
    function renderRows() {
      const c = paintControls();
      const pool = poolRows();
      const outside = pool.filter(r => (r.reasons || []).includes('outside your role family')).length;
      familyCount.textContent = outside && !f.showBelow ? ' (' + outside + ' hidden as outside your role family)' : '';
      let rowsNow = L.sortRows(L.applyFilters(pool, f, { now: Date.now() }), state.sort, Date.now());
      const parts = state.sort === 'fit' ? L.splitNew(rowsNow, state.visitPrev) : { fresh: [], earlier: rowsNow };
      const seq = [];
      if (parts.fresh.length) {
        bandNew.textContent = 'New since your last visit (' + L.agoLabel(state.visitPrev, Date.now()) + ')';
        seq.push(bandNew);
        rowsNow = parts.fresh.concat(parts.earlier);
      }
      parts.fresh.forEach(function (r) { seq.push(r); });
      if (parts.fresh.length && parts.earlier.length) seq.push(bandOld);
      parts.earlier.forEach(function (r) { seq.push(r); });
      visible = rowsNow;
      if (visible.length && !visible.some(function (r) { return r.posting_id === state.selected; })) state.selected = visible[0].posting_id;
      if (!visible.length) state.selected = '';

      // keep the scroll steady: the selected row (if on screen) stays where it is
      const anchor = nodes[state.selected] && nodes[state.selected].li.isConnected ? nodes[state.selected].li : null;
      const before = anchor ? anchor.offsetTop - scroll.scrollTop : null;
      const top = scroll.scrollTop;
      const want = seq.map(function (x) {
        if (x === bandNew || x === bandOld) return x;
        const n = nodes[x.posting_id] || (nodes[x.posting_id] = makeRow(x));
        paintRow(n, x);
        return n.li;
      });
      let cur = rows.firstChild;
      want.forEach(function (node) {
        if (node === cur) cur = cur.nextSibling; else rows.insertBefore(node, cur);
      });
      while (cur) { const next = cur.nextSibling; rows.removeChild(cur); cur = next; }
      const keep = {};
      visible.forEach(function (r) { keep[r.posting_id] = 1; });
      Object.keys(nodes).forEach(function (id) { if (!keep[id]) { nodes[id].off(); delete nodes[id]; } });
      if (anchor && anchor.isConnected && before !== null && before >= 0 && before <= scroll.clientHeight) scroll.scrollTop = anchor.offsetTop - before;
      else scroll.scrollTop = top;

      const waiting = !!list.loading && !list.rows.length;
      rows.setAttribute('aria-busy', list.loading ? 'true' : 'false');
      rows.hidden = !visible.length;
      paintEmpty(waiting, c);
      const newCount = parts.fresh.length;
      count.textContent = !c.known ? '' : (c.shown === c.total ? String(c.total) : c.shown + ' of ' + c.total) + (newCount ? ' · ' + newCount + ' new' : '');
      paintBulk();
      paintDetail(false);
    }
    function paintEmpty(waiting, c) {
      empty.textContent = '';
      empty.hidden = visible.length > 0;
      if (visible.length) return;
      if (waiting) { empty.appendChild(JK.skeleton(6, state.firstRun ? 'Ranking your postings for the first time…' : 'Ranking your postings…')); return; }
      if (list.error && !list.rows.length) return;
      if (c.total && !c.shown) {
        empty.appendChild(el('p', { text: 'No posting passes these filters.' }));
        if (!f.showBelow && poolRows().some(r => r.below_floor)) {
          empty.appendChild(button('Include jobs below my floors', {}, function () { f.showBelow = true; changed(); }));
        }
        empty.appendChild(button('Clear the filters and search', {}, function () { Object.assign(f, L.defaultFilters()); state.query = ''; const s = document.getElementById('search'); if (s) s.value = ''; changed(); }));
      } else if (!list.rows.length) {
        empty.appendChild(el('p', { id: 'empty-picks', text: 'No postings yet. Add one by pasting its text or a link, or turn on a source and fetch.' }));
        empty.appendChild(el('p', {}, [button('+ Add a posting', { 'class': 'primary' }, openAdd), el('a', { 'class': 'buttonlike', href: '#/sources', text: 'Open Sources' })]));
      } else {
        empty.appendChild(el('p', { text: 'Nothing new to triage. Everything here is picked or skipped.' }));
        empty.appendChild(el('p', {}, [el('a', { 'class': 'buttonlike', href: '#/picks', text: 'Open My picks' }), el('a', { 'class': 'buttonlike', href: '#/sources', text: 'Fetch from Sources' })]));
      }
    }
    function paintStatusLine() {
      const bits = [];
      if (list.fromSaved && list.savedAt) bits.push('Showing the list saved ' + L.agoLabel(list.savedAt, Date.now()));
      else if (list.rankedAt) { const a = L.agoLabel(list.rankedAt, Date.now()); if (a) bits.push('Updated ' + a); }
      if (list.loading && !list.rows.length) bits.push('Ranking your postings…');
      else if (list.loading || list.stale) bits.push('Refreshing…' + (list.progress ? ' ' + list.progress.done + ' of ' + list.progress.total : ''));
      if (state.fetchNote) bits.push(state.fetchNote);
      status.textContent = bits.join(' · ');
      if (list.loading || list.stale) status.setAttribute('aria-busy', 'true'); else status.removeAttribute('aria-busy');
      alertBox.textContent = '';
      if (list.error) alertBox.appendChild(JK.errorBox(list.error + (list.rows.length ? ' The list below is the last one that loaded.' : ''), function () { JK.loadList(); }));
    }
    function paintBanner() {
      banner.textContent = '';
      const p = state.profile;
      const n = p ? L.profileProblems(p).length + JK.unplaced().length : 0;
      if (!n || state.bannerClosed) return;
      banner.appendChild(el('p', { 'class': 'banner caution', role: 'status' }, [
        el('span', { text: '⚠ Check your profile: ' + n + (n === 1 ? ' thing looks' : ' things look') + ' wrong. ' }),
        el('a', { href: '#/profile', 'class': 'buttonlike small', text: 'Review' }),
        button('Hide', { 'class': 'small link', 'aria-label': 'Hide this notice until the page is reloaded' }, function () { state.bannerClosed = true; paintBanner(); })]));
    }

    // -- selection and the selected posting --
    function choose(id, focusRow) {
      const old = state.selected;
      state.selected = id;
      [old, id].forEach(function (x) { const n = nodes[x], r = x && JK.rowById(x); if (n && r) paintRow(n, r); });
      const n = nodes[id];
      if (n) { n.li.scrollIntoView({ block: 'nearest' }); if (focusRow) n.main.focus({ preventScroll: true }); }
      paintDetail(false);
    }
    function move(step) {
      if (!visible.length) return;
      const i = visible.findIndex(function (r) { return r.posting_id === state.selected; });
      const j = Math.max(0, Math.min(visible.length - 1, (i < 0 ? 0 : i) + step));
      choose(visible[j].posting_id, true);
    }
    function current() { return state.selected ? JK.rowById(state.selected) : null; }
    let dParts = null;
    function paintDetail(statusOnly) {
      const row = current();
      if (!row) {
        detailKey = ''; dParts = null;
        detail.textContent = '';
        detail.appendChild(list.loading && !list.rows.length ? JK.skeleton(5, 'Waiting for the list…') : el('p', { 'class': 'muted empty', text: 'Select a posting to read it here.' }));
        return;
      }
      const key = row.posting_id + '|' + row.score + '|' + (row.matched || []).length + '|' + (row.missing || []).length;
      if (key !== detailKey || !dParts) { detailKey = key; buildDetail(row); }
      else if (!statusOnly) paintPostingText(row);
      paintDetailActions(row);
    }
    function paintDetailActions(row) {
      if (!dParts) return;
      const id = row.posting_id, u = ui[id], b = JK.rowOps.busy(id);
      const picked = row.state === 'picked', skipped = row.state === 'skipped';
      dParts.pick.hidden = picked || skipped;
      dParts.pick.disabled = b;
      dParts.pick.textContent = u && u.phase === 'picking' ? 'Picking…' : 'Pick and tailor';
      if (u && u.phase === 'picking') dParts.pick.setAttribute('aria-busy', 'true'); else dParts.pick.removeAttribute('aria-busy');
      dParts.skip.hidden = skipped;
      dParts.skip.disabled = b;
      dParts.skip.textContent = u && u.phase === 'skipping' ? 'Skipping…' : 'Skip';
      paintStatus(dParts.status, row, 'detail');
    }
    function paintPostingText(row) {
      if (!dParts) return;
      const ps = state.postings, box = dParts.text;
      const p = ps.byId && ps.byId[row.posting_id];
      if (p) {
        if (box.getAttribute('data-for') === row.posting_id) return;
        box.textContent = '';
        box.setAttribute('data-for', row.posting_id);
        box.removeAttribute('aria-busy');
        box.appendChild(el('div', { 'class': 'posting-text', text: p.description || 'This posting has no text.' }));
        return;
      }
      box.removeAttribute('data-for');
      box.textContent = '';
      if (ps.error && !ps.loading) { box.appendChild(JK.errorBox(ps.error, function () { loadText(true); })); return; }
      box.appendChild(JK.skeleton(4, 'Loading the posting text…'));
      loadText(!!ps.byId);
    }
    function loadText(force) {
      JK.loadPostings(force).then(function () { if (app.contains(detail)) { const r = current(); if (r) paintPostingText(r); } });
    }
    function buildDetail(row) {
      const wm = row.work_mode || {};
      const days = L.ageDays(row, Date.now());
      const meta = [wm.label, row.location && (wm.label || '').indexOf(row.location) < 0 ? row.location : '', days === null ? '' : (days === 0 ? 'posted today' : days + (days === 1 ? ' day' : ' days') + ' old'), row.source ? 'from ' + row.source : ''].filter(Boolean).join(' · ');
      const pickBtn = button('Pick and tailor', { id: 'd-pick', 'class': 'primary', 'data-key': 'p' }, function () { pick(row); });
      const skipBtn = button('Skip', { id: 'd-skip', 'data-key': 'x' }, function () { skipAndAdvance(row); });
      const link = L.webLink(row.url);
      const openLink = link ? el('a', { id: 'd-open', 'class': 'buttonlike', href: link, target: '_blank', rel: 'noopener noreferrer', 'data-key': 'o', text: 'Open posting ↗' }) : el('span', { 'class': 'muted', id: 'd-nolink', text: row.url ? 'Link not opened, it is not a web address: ' + String(row.url).slice(0, 200) : 'No link: this posting was pasted.' });
      const st = el('div', { 'class': 'rowstatus detail-status', hidden: 'hidden' });
      const why = [];
      (row.matched || []).forEach(function (m) {
        const via = (m.items || []).map(function (i) { return i.label; }).join('; ');
        why.push(el('li', { 'class': 'yes' }, [el('span', { 'class': 'mark', 'aria-hidden': 'true', text: '✓' }), el('span', { 'class': 'sr-only', text: 'Matched: ' }), el('span', { text: m.requirement }), via ? el('span', { 'class': 'muted via', text: ' — ' + via }) : null]));
      });
      (row.missing || []).forEach(function (m) {
        why.push(el('li', { 'class': 'no' }, [el('span', { 'class': 'mark', 'aria-hidden': 'true', text: '✗' }), el('span', { 'class': 'sr-only', text: 'Missing: ' }), el('span', { text: m }), el('span', { 'class': 'muted via', text: ' — not in your profile' })]));
      });
      const kids = [
        el('p', { 'class': 'd-company', text: row.company || 'Unknown company' }),
        el('h2', { 'class': 'd-title' }, [el('span', { text: row.title || 'Untitled posting' }), el('span', { 'class': 'fit', text: 'fit ' + row.score })]),
        el('p', { 'class': 'muted d-meta', text: meta }),
        el('p', { 'class': 'actions' }, [pickBtn, skipBtn, openLink]),
        st,
        el('h3', { text: 'Why it fits' })
      ];
      if (why.length) kids.push(el('ul', { 'class': 'why' }, why));
      else kids.push(el('p', { 'class': 'muted', text: 'No stated requirements were found in this posting.' }));
      if ((row.reasons || []).length) kids.push(el('ul', { 'class': 'reasons muted' }, row.reasons.map(function (x) { return el('li', { text: x }); })));
      const nice = (row.nice_to_have || []).map(function (x) { return typeof x === 'string' ? x : x && x.requirement; }).filter(Boolean);
      if (nice.length) kids.push(el('p', { 'class': 'muted', text: 'Nice to have: ' + nice.join('; ') }));
      const fitSlot = el('div', { 'class': 'fit-slot' });
      const fitD = el('details', { 'class': 'fit-details' }, [el('summary', { text: 'Fit check: answer questions about gaps' }), fitSlot]);
      fitD.addEventListener('toggle', function () { if (fitD.open && !fitSlot.firstChild) fitSlot.appendChild(JK.fitPanel(row)); });
      const text = el('div', { 'class': 'd-text' });
      kids.push(fitD, el('h3', { text: 'The posting' }), text);
      detail.textContent = '';
      kids.forEach(function (k) { detail.appendChild(k); });
      detail.scrollTop = 0;
      dParts = { pick: pickBtn, skip: skipBtn, status: st, text: text };
      paintPostingText(row);
    }
    async function skipAndAdvance(row) {
      const i = visible.findIndex(function (r) { return r.posting_id === row.posting_id; });
      const ok = await skip(row);
      if (ok && state.selected === row.posting_id && app.contains(detail)) {
        const next = visible[i + 1] || visible[i - 1];
        if (next && next.posting_id !== row.posting_id) choose(next.posting_id, document.activeElement === document.body || rows.contains(document.activeElement));
      }
    }

    // -- bulk skip --
    function checkedIds() { return visible.filter(function (r) { return state.checked[r.posting_id] && r.state === 'new'; }).map(function (r) { return r.posting_id; }); }
    function paintBulk() {
      if (bulkBtn.getAttribute('aria-busy') === 'true') return;
      const n = checkedIds().length;
      bulkBtn.disabled = !n;
      bulkBtn.textContent = n ? 'Skip selected (' + n + ')' : 'Skip selected';
    }
    async function bulkSkip() {
      const ids = checkedIds();
      if (!ids.length) return;
      bulkBtn.disabled = true; bulkBtn.setAttribute('aria-busy', 'true');
      bulkNote.textContent = '';
      const done = [];
      for (let i = 0; i < ids.length; i++) {
        bulkBtn.textContent = 'Skipping ' + (i + 1) + ' of ' + ids.length + '…';
        const row = JK.rowById(ids[i]);
        if (row && await skip(row)) done.push(ids[i]);
        delete state.checked[ids[i]];
      }
      state.lastSkipped = done;
      bulkBtn.removeAttribute('aria-busy');
      paintBulk();
      const failed = ids.length - done.length;
      bulkNote.textContent = '';
      bulkNote.appendChild(el('span', { text: 'Skipped ' + done.length + (failed ? '; ' + failed + ' could not be skipped (see the rows). ' : '. ') }));
      if (done.length) {
        const undoAll = button('Undo', { 'class': 'small', id: 'bulk-undo' }, function () { undoLast(); bulkNote.textContent = ''; });
        bulkNote.appendChild(undoAll);
        setTimeout(function () { if (bulkNote.contains(undoAll)) bulkNote.textContent = ''; }, UNDO_MS);
      }
    }
    function undoLast() {
      (state.lastSkipped || []).forEach(function (id) { const r = JK.rowById(id); if (r && ui[id] && ui[id].phase === 'skipped') undo(r); });
      state.lastSkipped = [];
    }

    const gapBtn = button('Common gaps', { 'class': 'small' }, function () {
      const ids = visible.filter(r => r.state !== 'skipped').map(r => r.posting_id);
      const panel = el('div'), note = el('p', { role: 'status' }), made = el('div', { 'class': 'gap-make-bullet' });
      const box = el('dialog', { 'aria-label': 'Common gaps' }, [
        el('h2', { text: 'Common gaps' }), note, made, panel,
        button('Close', {}, () => box.close())
      ]);
      document.body.appendChild(box);
      box.addEventListener('close', () => box.remove());
      box.showModal();

      function load() {
        panel.textContent = 'Checking filtered jobs…';
        api('POST', '/api/common-gaps', { ids, showBelow: f.showBelow }).then(function (r) {
          if (!r.ok) { panel.textContent = r.body.error || 'Could not check jobs.'; return; }
          showQuestion(r.body.question, r.body.max_text, r.body.bank);
          showDeclined(r.body.declined || []);
        });
      }
      function showDeclined(list) {
        if (!list.length) return;
        panel.appendChild(el('h3', { text: 'Declined (' + list.length + ')' }));
        panel.appendChild(el('ul', { 'class': 'gap-declined' }, list.map(function (x) {
          const undo = x.undo ? button('Undo', { 'class': 'small link' }, function () {   // reopens the question once
            JK.action(undo, { run: sig => api('POST', '/api/common-gaps', { ids, showBelow: f.showBelow, action: 'undo', id: x.id }, sig),
              done: function () { note.textContent = 'Question reopened.'; load(); } });
          }) : null;
          return el('li', {}, [el('span', { text: x.requirement }), el('span', { 'class': 'muted', text: ' \u2014 ' + x.state }), undo]);
        })));
      }
      function showQuestion(q, limit, bank) {
        const p = state.profile;
        panel.textContent = '';
        panel.appendChild(el('p', { text: q ? 'Have you done this? ' + q.requirement + ' (' + q.count + ' jobs, ' + q.hard + ' required)' : 'No recurring gaps in these jobs.' }));
        const exits = (q && q.exits) || { never: 'I have never done that', enough: "That's all I have" };
        if (q && q.would_add) panel.appendChild(el('p', { 'class': 'muted gap-would-add', text: q.would_add }));
        const followNote = el('div', { 'class': 'gap-follow-up', 'aria-live': 'polite' });
        let offerYes = null;
        function showFollowUp(fu) {
          followNote.textContent = '';
          if (!fu) return;
          followNote.appendChild(el('p', {}, [el('span', { 'class': 'muted', text: 'You said: ' }), el('q', { text: fu.so_far })]));
          followNote.appendChild(el('p', { text: fu.follow_up_question }));
          followNote.appendChild(el('p', { 'class': 'muted', text: fu.reason }));
          if (fu.offer) {   // one click confirms the preselected role
            offerYes = button('Yes, at ' + fu.offer.label, { 'class': 'gap-offer-yes' }, () => submit('yes', fu.offer.id));
            followNote.appendChild(offerYes);
          }
        }
        function option(value, text) { return el('option', { value, text }); }
        const target = el('select', {}, [option('', 'Choose…')]
          .concat(p.roles.map(x => option(x.id, [x.title, x.company].filter(Boolean).join(' at ') || x.id)),
                  (p.projects || []).map(x => option(x.id, x.name)),
                  [option('+role', 'Add a role'), option('+project', 'Add a project')]));
        // the matched role is preselected: the app's guess, which counts as "where" only once changed or confirmed
        if (q && q.target && Array.from(target.options).some(o => o.value === q.target)) target.value = q.target;
        let targetTouched = false;
        target.addEventListener('change', function () { targetTouched = true; });
        const name = el('input'), company = el('input');
        const line = el('select', {}, [option('', 'Choose an unplaced line…')]);
        const count = el('span', { 'aria-live': 'polite' });
        const more = button('Show more', {}, function () {
          JK.action(more, {
            run: sig => api('POST', '/api/common-gaps', { ids: [], action: 'bank', offset: line.options.length - 1 }, sig),
            done: appendPage
          });
        });
        function appendPage(page) {
          page.lines.forEach(value => line.appendChild(option(value, value)));
          const shown = line.options.length - 1;
          count.textContent = (page.error ? page.error + ' ' : '') + shown + ' of ' + page.total + ' bullet bank lines shown';
          more.hidden = shown >= page.total;
        }
        appendPage(bank);
        const text = el('textarea', { rows: '3', maxlength: limit }), impact = el('input', { maxlength: limit });
        let linking = !q, typed = '';
        function submit(action, confirmTarget) {
          const btn = confirmTarget ? offerYes : action === 'skip' ? skip : action === 'no' ? no : action === 'enough' ? enough : save;
          const candidate = line.value;
          const body = { ids, showBelow: f.showBelow, action, id: q && q.id };
          if (btn === save || btn === enough || btn === offerYes) Object.assign(body, {
            target: confirmTarget || target.value, target_confirmed: targetTouched || !!confirmTarget, name: name.value, company: company.value,
            text: candidate || text.value, impact: candidate ? '' : impact.value
          });
          if (btn === save && candidate) body.candidate = line.selectedIndex - 1;
          JK.action(btn, { run: sig => api('POST', '/api/common-gaps', body, sig), done: function (result) {
            if (result.follow_up) {   // one follow-up: the form stays open, what was written is kept with it
              showFollowUp(result.follow_up);
              text.value = ''; impact.value = '';
              save.textContent = 'Add to my answer';
              note.textContent = 'One follow-up question.';
              return;
            }
            if (result.profile) {
              state.profile = result.profile;
              state.profileRev = result.revision;   // the saved profile's revision, for a Profile save
              JK.paintShell();
              JK.loadList();
              note.textContent = result.improved.length ? 'Fit improved for ' + result.improved.map(x =>
                [x.title, x.company].filter(Boolean).join(' at ') + ' (' + x.id + ') ' + x.before + ' → ' + x.after).join(', ') : 'Saved. No fit scores increased.';
              // the answer is evidence: it prints only as a bullet made from it and confirmed
              made.textContent = '';
              if (result.saved) made.appendChild(JK.makeBullet(result.saved, result.places || [], function (b) {
                made.textContent = ''; made.appendChild(el('p', { 'class': 'muted', text: 'Bullet added to your profile.' }));
                if (b && b.answers) JK.loadList();
              }));
            } else note.textContent = 'Recorded.';
            load();
          } });
        }
        const no = button(exits.never, {}, () => submit('no')), skip = button('Skip', {}, () => submit('skip'));
        const enough = button(exits.enough, {}, () => submit('enough'));
        const choices = el('p');
        if (q) panel.appendChild(choices);
        if (!bank.total) panel.appendChild(count);
        if (!q && !bank.total) return;
        function field(label, control) { return el('label', { 'class': 'field' }, [el('span', { text: label }), control]); }
        const save = button('Save answer', { 'class': 'primary' }, () => submit(linking ? 'link' : 'yes'));
        const form = el('div', {}, [field('Role or project', target), field('Title or project name', name),
          field('Company (optional)', company), bank.total ? el('div', {}, [field('Link a bullet bank line', line), count, more]) : null,
          followNote, field('What did you do?', text), field('Impact (optional)', impact), save, enough]);
        function update() {
          name.parentNode.hidden = !target.value.startsWith('+');
          company.parentNode.hidden = target.value !== '+role';
          impact.parentNode.hidden = linking || !!line.value;
          save.textContent = linking ? 'Confirm and link' : q && q.follow_up ? 'Add to my answer' : 'Save answer';
          enough.hidden = linking || !q;
          text.parentNode.hidden = linking && !line.value;
          text.readOnly = !!line.value;
          save.disabled = linking && !line.value;
        }
        target.addEventListener('change', update);
        line.addEventListener('change', function () {
          if (!text.readOnly) typed = text.value;
          text.value = line.value || typed;
          update();
        });
        update();
        form.hidden = !!q && !q.follow_up;
        if (q && q.follow_up) showFollowUp(q);
        if (q) {
          function openForm(link) { linking = link; form.hidden = false; update(); target.focus(); }
          choices.appendChild(button('Yes', {}, () => openForm(false)));
          choices.appendChild(no);
          choices.appendChild(skip);
          if (bank.total) choices.appendChild(button('Link a separate bullet', {}, () => openForm(true)));
        }
        panel.appendChild(form);
      }
      load();
    });

    // -- add a posting --
    let dialog = null;
    function openAdd() {
      if (dialog) dialog.remove();
      const text = el('textarea', { id: 'paste-text', rows: '8' }), title = el('input', { type: 'text', id: 'paste-title' }), company = el('input', { type: 'text', id: 'paste-company' });
      const url = el('input', { type: 'url', id: 'posting-url', placeholder: 'https://' });
      const note = el('p', { role: 'status', 'class': 'muted', id: 'add-status' });
      function added(b) {
        const p = b.posting || {};
        dialog.close();
        state.fetchNote = b.duplicate ? 'That posting was already in the list.' : 'Added ' + (p.title || 'the posting') + '.';
        if (p.id) { state.selected = p.id; state.sticky[p.id] = 1; }
        if (state.postings.byId && p.id) state.postings.byId[p.id] = p;
        paintStatusLine();
        JK.loadList().then(function () { state.fetchNote = ''; });
      }
      const addText = button('Add pasted text', { id: 'add-text', 'class': 'primary' }, function () {
        JK.action(addText, { busy: 'Adding…', run: function (sig) { return api('POST', '/api/postings/paste', { text: text.value, title: title.value, company: company.value }, sig); }, done: added });
      });
      const addUrl = button('Add from link', { id: 'add-url', 'class': 'primary' }, function () {
        JK.action(addUrl, { busy: 'Fetching…', timeout: 45000, run: function (sig) { return api('POST', '/api/postings/url', { url: url.value }, sig); }, done: added });
      });
      dialog = el('dialog', { id: 'add-dialog', 'aria-labelledby': 'add-h' }, [
        el('h2', { id: 'add-h', text: 'Add a posting' }),
        el('label', { 'class': 'field' }, [el('span', { text: 'Paste the posting text' }), text]),
        el('div', { 'class': 'two' }, [el('label', { 'class': 'field' }, [el('span', { text: 'Title (optional)' }), title]), el('label', { 'class': 'field' }, [el('span', { text: 'Company (optional)' }), company])]),
        el('p', {}, [addText]),
        el('hr'),
        el('label', { 'class': 'field' }, [el('span', { text: 'Or a link to a Greenhouse, Lever or Ashby posting (fetched once)' }), url]),
        el('p', {}, [addUrl]),
        note,
        el('p', { 'class': 'dialog-foot' }, [button('Close', { id: 'add-close' }, function () { dialog.close(); })])
      ]);
      document.body.appendChild(dialog);
      dialog.addEventListener('close', function () { addBtn.focus(); });
      if (dialog.showModal) dialog.showModal(); else dialog.setAttribute('open', 'open');
      text.focus();
    }

    // -- first fetch after the first run, when the app has keyword sources --
    async function firstFetch() {
      const s = state.pendingSearch;
      state.pendingSearch = null;
      state.fetchNote = 'Fetching from your sources…';
      paintStatusLine();
      const cur = await api('GET', '/api/settings/sources');
      if (cur.ok && cur.body && !Array.isArray(cur.body)) {
        const body = Object.assign({}, cur.body, { keywords: { keywords: s.keywords, location: s.location, remote: s.remote, max_age_days: s.max_age_days } });
        await api('PUT', '/api/settings/sources', body);
      }
      const r = await api('POST', '/api/sources/refresh', {});
      state.fetchNote = r.ok ? (r.body.sources || []).filter(function (x) { return x.ran; }).map(function (x) { return x.source + ' ' + (x.error ? 'failed' : x.added + ' new'); }).join(' · ') : 'Fetch failed: ' + (r.body.error || 'unknown reason');
      paintStatusLine();
      JK.loadPostings(true);
      JK.loadList();
    }

    JK.show(
      el('section', { 'class': 'listpane', 'aria-label': 'Postings' }, [
        el('header', { 'class': 'listhead' }, [
          el('div', { 'class': 'titleline' }, [el('h1', { 'data-screen': 'home', text: 'New' }), count, sort]),
          status, alertBox,
          el('p', { 'class': 'toolbar' }, [addBtn, gapBtn, bulkBtn, bulkNote]),
          filterBar
        ]),
        scroll, banner,
        el('p', { 'class': 'keyhint muted', 'aria-label': 'Keys: j and k move, p picks, x skips, o opens the posting, u undoes a skip, slash searches' }, [
          el('kbd', { text: 'j' }), el('kbd', { text: 'k' }), ' move · ', el('kbd', { text: 'p' }), ' pick · ', el('kbd', { text: 'x' }), ' skip · ', el('kbd', { text: 'o' }), ' open · ', el('kbd', { text: 'u' }), ' undo · ', el('kbd', { text: '/' }), ' search'])
      ]),
      detail
    );

    const offs2 = [
      JK.on('list', function () { paintStatusLine(); renderRows(); }),
      JK.on('rows', function () { paintBulk(); }),
      JK.on('relist', function () { renderRows(); }),
      JK.on('query', function () { f.q = state.query || ''; renderRows(); }),
      JK.on('provider', function () { const r = current(); if (r) paintDetailActions(r); })
    ];
    offs = offs2;
    const tick = setInterval(paintStatusLine, 30000);
    JK.keys = {
      j: function () { move(1); }, k: function () { move(-1); }, ArrowDown: function (ev) { if (rows.contains(ev.target)) move(1); }, ArrowUp: function (ev) { if (rows.contains(ev.target)) move(-1); },
      p: function () { const r = current(); if (r && r.state === 'new') pick(r); },
      x: function () { const r = current(); if (r && r.state === 'new') skipAndAdvance(r); },
      o: function () { const r = current(); const link = r ? L.webLink(r.url) : ''; if (link) window.open(link, '_blank', 'noopener,noreferrer'); else JK.announce('This posting has no link.'); },
      u: function () { undoLast(); }
    };
    JK.cleanup = function () {
      clearInterval(tick);
      offs.forEach(function (off) { off(); });
      Object.keys(nodes).forEach(function (id) { nodes[id].off(); });
      // leaving the screen ends every pending Undo: the rows are gone, so the skips stand
      Object.keys(ui).forEach(function (id) { if (ui[id].phase === 'skipped') { clearTimeout(ui[id].timer); clearInterval(ui[id].tick); delete ui[id]; } });
      state.sticky = {};
      if (dialog) dialog.remove();
    };

    paintStatusLine();
    paintBanner();
    renderRows();
    if (state.pendingSearch) firstFetch();
  }

  JK.route('new', triage);
})();
