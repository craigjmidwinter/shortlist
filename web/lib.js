/* Pure logic for the page: filters, counts, ages, the action runner and profile edits. No DOM, no network.
   Loaded by the page as window.JKLib and by tests/js/lib.test.js through require(). */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.JKLib = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  const DAY = 86400000;
  const MODES = ['remote', 'hybrid', 'onsite'];
  const MODE_LABEL = { remote: 'Remote', hybrid: 'Hybrid', onsite: 'On-site', unknown: 'Not stated' };

  function clone(x) { return JSON.parse(JSON.stringify(x)); }
  function lower(s) { return String(s == null ? '' : s).toLowerCase(); }
  function list(v) { return Array.isArray(v) ? v : []; }
  function splitList(text) {
    const seen = {}, out = [];
    String(text || '').split(/[,\n]/).forEach(function (t) {
      t = t.trim();
      if (t && !seen[t.toLowerCase()]) { seen[t.toLowerCase()] = 1; out.push(t); }
    });
    return out;
  }

  // ---- time ---------------------------------------------------------------

  function parseTime(v) {
    if (!v || typeof v !== 'string') return null;
    const t = Date.parse(/^\d{4}-\d\d-\d\d$/.test(v) ? v + 'T00:00:00' : v);
    return isNaN(t) ? null : t;
  }
  /** Whole days since the posting was posted (else since it was added). null when neither date can be read. */
  function ageDays(row, now) {
    const t = parseTime(row.posted_at) || parseTime(row.added_at);
    if (t === null) return null;
    return Math.max(0, Math.floor(((now || Date.now()) - t) / DAY));
  }
  function ageLabel(days) { return days === null || days === undefined ? '' : days === 0 ? 'today' : days + 'd'; }
  /** "just now", "3 min ago", "2 h ago", "4 days ago". '' when the time cannot be read. */
  function agoLabel(iso, now) {
    const t = typeof iso === 'number' ? iso : parseTime(iso);
    if (t === null) return '';
    const s = Math.max(0, ((now || Date.now()) - t) / 1000);
    if (s < 60) return 'just now';
    if (s < 3600) return Math.floor(s / 60) + ' min ago';
    if (s < 86400) return Math.floor(s / 3600) + ' h ago';
    const d = Math.floor(s / 86400);
    return d + (d === 1 ? ' day ago' : ' days ago');
  }

  // ---- filters ------------------------------------------------------------

  function defaultFilters() {
    return { q: '', keywords: [], modes: [], nearMe: false, location: '', salaryFloor: null, hideNoSalary: false,
             maxAgeDays: null, families: [], sources: [], companiesOnly: [], companiesHide: [], showBelow: false, showSkipped: false };
  }
  /** A saved or typed filter set made safe: unknown keys dropped, wrong types replaced by the defaults. */
  function cleanFilters(f) {
    const d = defaultFilters();
    if (!f || typeof f !== 'object') return d;
    const strs = function (v) { return list(v).filter(function (x) { return typeof x === 'string' && x.trim(); }).map(function (x) { return x.trim(); }); };
    const num = function (v) { return typeof v === 'number' && isFinite(v) && v > 0 ? v : null; };
    return { q: typeof f.q === 'string' ? f.q : '', keywords: strs(f.keywords),
             modes: strs(f.modes).filter(function (m) { return MODES.indexOf(m) >= 0; }), nearMe: f.nearMe === true,
             location: typeof f.location === 'string' ? f.location : '', salaryFloor: num(f.salaryFloor),
             hideNoSalary: f.hideNoSalary === true, maxAgeDays: num(f.maxAgeDays), families: strs(f.families),
             sources: strs(f.sources), companiesOnly: strs(f.companiesOnly), companiesHide: strs(f.companiesHide),
             showBelow: f.showBelow === true, showSkipped: f.showSkipped === true };
  }
  /** The highest pay figure the posting states, or null. A posting with no pay field has no salary stated. */
  function salaryOf(row) {
    let best = null;
    ['salary_max', 'max_amount', 'salary_min', 'min_amount', 'salary'].forEach(function (k) {
      const v = row[k];
      if (typeof v === 'number' && isFinite(v) && v > 0 && (best === null || v > best)) best = v;
    });
    return best;
  }
  function haystack(row) {
    if (row._hay) return row._hay;
    const parts = [row.title, row.company, row.location];
    list(row.matched).forEach(function (m) { parts.push(m && m.requirement); });
    list(row.missing).forEach(function (m) { parts.push(m); });
    list(row.nice_to_have).forEach(function (m) { parts.push(typeof m === 'string' ? m : m && m.requirement); });
    const hay = lower(parts.filter(Boolean).join(' \n '));
    try { Object.defineProperty(row, '_hay', { value: hay, enumerable: false, configurable: true }); } catch (e) { /* frozen row */ }
    return hay;
  }
  const TESTS = {
    floors: function (row, f) { return f.showBelow || !row.below_floor; },
    q: function (row, f) {
      const terms = lower(f.q).split(/\s+/).filter(Boolean);
      if (!terms.length) return true;
      const hay = haystack(row);
      return terms.every(function (t) { return hay.indexOf(t) >= 0; });
    },
    keywords: function (row, f) {
      if (!f.keywords.length) return true;
      const hay = haystack(row);
      return f.keywords.some(function (k) { return hay.indexOf(lower(k)) >= 0; });
    },
    modes: function (row, f) { return !f.modes.length || f.modes.indexOf((row.work_mode || {}).mode) >= 0; },
    nearMe: function (row, f) { return !f.nearMe || !!(row.work_mode && row.work_mode.local); },
    location: function (row, f) { return !f.location.trim() || lower(row.location).indexOf(lower(f.location.trim())) >= 0; },
    salary: function (row, f) {
      const s = salaryOf(row);
      if (s === null) return !f.hideNoSalary;
      return f.salaryFloor === null || s >= f.salaryFloor;
    },
    age: function (row, f, ctx) {
      if (f.maxAgeDays === null) return true;
      const d = ageDays(row, ctx && ctx.now);
      return d === null || d <= f.maxAgeDays;
    },
    families: function (row, f) { return !f.families.length || f.families.indexOf(row.role_family || '') >= 0; },
    sources: function (row, f) { return !f.sources.length || f.sources.indexOf(row.source || '') >= 0; },
    companies: function (row, f) {
      const c = lower(row.company);
      const hit = function (names) { return names.some(function (n) { return c.indexOf(lower(n)) >= 0; }); };
      if (f.companiesHide.length && c && hit(f.companiesHide)) return false;
      return !f.companiesOnly.length || hit(f.companiesOnly);
    }
  };
  function passes(row, f, ctx, skip) {
    for (const k in TESTS) if (k !== skip && !TESTS[k](row, f, ctx)) return false;
    return true;
  }
  /** Rows that pass every filter, in the order given. Filters only narrow: they never re-rank. */
  function applyFilters(rows, f, ctx) { return rows.filter(function (r) { return passes(r, f, ctx); }); }
  /** How many filters are narrowing the list (the search box and "show skipped" are not counted). */
  function activeCount(f) {
    return (f.keywords.length ? 1 : 0) + (f.modes.length ? 1 : 0) + (f.nearMe ? 1 : 0) + (f.location.trim() ? 1 : 0) +
      (f.salaryFloor !== null ? 1 : 0) + (f.hideNoSalary ? 1 : 0) + (f.maxAgeDays !== null ? 1 : 0) + (f.families.length ? 1 : 0) +
      (f.sources.length ? 1 : 0) + (f.companiesOnly.length ? 1 : 0) + (f.companiesHide.length ? 1 : 0);
  }
  /** Live counts for the filter bar. Each option's count is what the list would hold with that option chosen
      and every other filter left as it is. */
  function facetCounts(rows, f, ctx) {
    const out = { total: rows.length, shown: 0, modes: { remote: 0, hybrid: 0, onsite: 0, unknown: 0 }, nearMe: 0,
                  families: {}, sources: {}, noSalary: 0, withSalary: 0 };
    rows.forEach(function (r) {
      if (passes(r, f, ctx)) out.shown++;
      if (passes(r, f, ctx, 'modes')) { const m = (r.work_mode || {}).mode || 'unknown'; out.modes[m] = (out.modes[m] || 0) + 1; }
      if (passes(r, f, ctx, 'nearMe') && r.work_mode && r.work_mode.local) out.nearMe++;
      if (passes(r, f, ctx, 'families')) { const k = r.role_family || ''; if (k) out.families[k] = (out.families[k] || 0) + 1; }
      if (passes(r, f, ctx, 'sources')) { const k = r.source || ''; if (k) out.sources[k] = (out.sources[k] || 0) + 1; }
      if (passes(r, f, ctx, 'salary')) { if (salaryOf(r) === null) out.noSalary++; else out.withSalary++; }
    });
    return out;
  }
  /** Split an ordered list into rows added since the last visit and the rest. Order inside each part is kept. */
  function splitNew(rows, lastVisit) {
    const t = typeof lastVisit === 'number' ? lastVisit : parseTime(lastVisit);
    const fresh = [], earlier = [];
    rows.forEach(function (r) {
      const a = parseTime(r.added_at);
      (t !== null && a !== null && a > t ? fresh : earlier).push(r);
    });
    return { fresh: fresh, earlier: earlier };
  }
  /** 'fit' keeps the server's ranked order. 'newest' sorts by age, ties in ranked order. Returns a new list. */
  function sortRows(rows, mode, now) {
    if (mode !== 'newest') return rows.slice();
    return rows.map(function (r, i) { const d = ageDays(r, now); return { r: r, i: i, d: d === null ? Infinity : d }; })
      .sort(function (a, b) { return a.d - b.d || a.i - b.i; }).map(function (x) { return x.r; });
  }
  function money(n, currency) {
    if (typeof n !== 'number' || !isFinite(n)) return '';
    const s = n >= 1000 ? Math.round(n / 1000) + 'k' : String(Math.round(n));
    return (currency ? currency + ' ' : '') + s;
  }

  // ---- the action runner ---------------------------------------------------

  /** Run one action with a visible life cycle. `run` returns a promise of {ok, body}; `onState` hears
      'busy', then 'ok' (with the body) or 'error' (with a reason). A run that takes longer than `timeoutMs`
      ends as an error and its late answer is ignored. Never rejects. */
  function runAction(opts) {
    const timers = opts.timers || { set: function (fn, t) { return setTimeout(fn, t); }, clear: function (t) { clearTimeout(t); } };
    const ms = opts.timeoutMs || 15000;
    const say = opts.onState || function () {};
    return new Promise(function (resolve) {
      let done = false;
      function finish(state, value) {
        if (done) return;
        done = true;
        timers.clear(timer);
        say(state, value);
        resolve({ ok: state === 'ok', state: state, value: value });
      }
      const timer = timers.set(function () {
        if (opts.onTimeout) { try { opts.onTimeout(); } catch (e) { /* nothing to cancel */ } }
        finish('error', 'No answer after ' + Math.round(ms / 1000) + ' seconds. The app may be busy; try again.');
      }, ms);
      say('busy');
      let p;
      try { p = Promise.resolve(opts.run()); } catch (e) { p = Promise.reject(e); }
      p.then(function (r) {
        if (r && r.ok && !(r.body && r.body.ok === false)) return finish('ok', r.body);
        const b = (r && r.body) || {};
        finish('error', b.error || b.message || 'That did not work. Try again.');
      }, function () { finish('error', 'That did not work. Try again.'); });
    });
  }

  // ---- sources settings reply ------------------------------------------------

  const BOARD_SOURCES = ['greenhouse', 'lever', 'ashby'];
  /** Read GET /api/settings/sources in either shape: today's list, or a later object with a keyword block.
      Returns {sources, keywords (or null when the server has no keyword block), wrapped}. */
  function readSources(body) {
    let rows = [], kw = null, wrapped = false;
    if (Array.isArray(body)) rows = body;
    else if (body && typeof body === 'object') {
      wrapped = true;
      rows = list(body.sources);
      const k = body.keywords && !Array.isArray(body.keywords) && typeof body.keywords === 'object' ? body.keywords
        : (body.settings && typeof body.settings === 'object' ? body.settings : (Array.isArray(body.keywords) ? body : null));
      if (k) kw = { keywords: list(k.keywords).filter(function (x) { return typeof x === 'string'; }), location: typeof k.location === 'string' ? k.location : '',
                    remote: k.remote === true, max_age_days: typeof k.max_age_days === 'number' ? k.max_age_days : null };
    }
    rows = rows.filter(function (s) { return s && typeof s.source === 'string'; }).map(function (s) {
      const o = clone(s);
      o.is_board = Array.isArray(s.boards) || BOARD_SOURCES.indexOf(s.source) >= 0;
      o.boards = list(s.boards);
      o.enabled = s.enabled === true;
      return o;
    });
    return { sources: rows, keywords: kw, wrapped: wrapped };
  }
  /** Turn pasted lines (board names or links to a company's job board) into {source: [board names]}.
      A link is recognised by the board product named in its host; anything else is returned in `unknown`. */
  function parseBoardList(text) {
    const out = { greenhouse: [], lever: [], ashby: [], unknown: [] };
    String(text || '').split(/[\s,]+/).forEach(function (raw) {
      const line = raw.trim();
      if (!line) return;
      const m = /^(?:https?:\/\/)?([^\/?#]+)\/?([^?#]*)(?:\?([^#]*))?/i.exec(line);
      const host = m ? m[1].toLowerCase() : '';
      const src = /greenhouse/.test(host) ? 'greenhouse' : /lever/.test(host) ? 'lever' : /ashby/.test(host) ? 'ashby' : '';
      if (!src || !/\./.test(host)) { out.unknown.push(line); return; }
      let board = (m[2] || '').split('/').filter(Boolean)[0] || '';
      if (board === 'embed' || board === 'v1' || board === 'boards') {
        const q = /(?:^|&)for=([^&]+)/.exec(m[3] || '');
        const segs = (m[2] || '').split('/').filter(Boolean);
        board = q ? q[1] : (segs[segs.indexOf('boards') + 1] || '');
      }
      try { board = decodeURIComponent(board); } catch (e) { /* keep as written */ }
      if (!/^[A-Za-z0-9._-]{1,100}$/.test(board) || board === '.' || board === '..') { out.unknown.push(line); return; }
      if (out[src].indexOf(board) < 0) out[src].push(board);
    });
    return out;
  }

  // ---- profile edits -----------------------------------------------------------

  function allIds(p) {
    const ids = {};
    ['roles', 'skills', 'education', 'stories', 'answers', 'headlines', 'competencies', 'projects'].forEach(function (k) { list(p[k]).forEach(function (x) { if (x && x.id) ids[x.id] = 1; }); });
    list(p.roles).concat(list(p.projects)).forEach(function (r) { list(r.bullets).forEach(function (b) { if (b && b.id) ids[b.id] = 1; }); });
    list((p.preferences || {}).scoring_axes).forEach(function (x) { if (x && x.id) ids[x.id] = 1; });
    return ids;
  }
  /** A new id that no item in the profile uses: prefix-1, prefix-2 and so on (a bullet: role-1-b1, role-1-b2). */
  function newId(p, prefix, taken) {
    const ids = allIds(p);
    const stem = /-b$/.test(prefix) ? prefix : prefix + '-';   // bullets are role-1-b1; everything else is skill-1
    let i = 1;
    while (ids[stem + i] || (taken && taken[stem + i])) i++;
    if (taken) taken[stem + i] = 1;
    return stem + i;
  }
  function moveItem(arr, from, to) {
    const out = arr.slice();
    if (from < 0 || from >= out.length) return out;
    const x = out.splice(from, 1)[0];
    out.splice(Math.max(0, Math.min(out.length, to)), 0, x);
    return out;
  }
  /** Move a bullet to a place in the same or another role. Its id and text are kept, so drafts still cite it. */
  function moveBullet(profile, bulletId, toRoleId, toIndex) {
    const p = clone(profile);
    let moved = null;
    p.roles.forEach(function (r) {
      const i = r.bullets.findIndex(function (b) { return b.id === bulletId; });
      if (i >= 0) moved = r.bullets.splice(i, 1)[0];
    });
    const to = p.roles.find(function (r) { return r.id === toRoleId; });
    if (!moved || !to) return clone(profile);
    const at = toIndex === undefined || toIndex === null ? to.bullets.length : Math.max(0, Math.min(to.bullets.length, toIndex));
    to.bullets.splice(at, 0, moved);
    return p;
  }
  /** {item id: [posting id, ...]} for every profile item a saved draft cites. */
  function citedBy(drafts) {
    const out = {};
    function add(id, pid) { if (!id) return; (out[id] = out[id] || []); if (out[id].indexOf(pid) < 0) out[id].push(pid); }
    list(drafts).forEach(function (d) {
      if (!d) return;
      const pid = d.posting_id || '';
      list(d.summary && d.summary.cites).forEach(function (c) { add(c, pid); });
      list(d.roles).forEach(function (r) {
        add(r.role_id, pid);
        list(r.bullets).forEach(function (b) { list(b.cites).forEach(function (c) { add(c, pid); }); });
      });
      list(d.cover).forEach(function (c) { list(c.cites).forEach(function (x) { add(x, pid); }); });
      list(d.skills).forEach(function (c) { add(c, pid); });
      list(d.education).forEach(function (c) { add(c, pid); });
    });
    return out;
  }
  /** Plain-sentence problems for the banner on the list. Empty when the profile looks complete. */
  function profileProblems(p) {
    const out = [];
    if (!p) return out;
    const c = p.contact || {};
    if (!String(c.name || '').trim()) out.push('Your name is missing.');
    if (!String(c.email || '').trim()) out.push('Your email is missing.');
    if (!list(p.roles).length) out.push('No roles were found.');
    list(p.roles).forEach(function (r) {
      const what = [r.title, r.company].filter(Boolean).join(' at ') || 'A role';
      if (!String(r.title || '').trim() || !String(r.company || '').trim()) out.push(what + ' has no ' + (String(r.title || '').trim() ? 'company' : 'title') + '.');
      if (!String(r.start || '').trim()) out.push(what + ' has no start date.');
      if (!list(r.bullets).length) out.push(what + ' has no bullets, so it will not appear on a resume.');
    });
    if (!list(p.skills).length) out.push('No skills are listed.');
    return out;
  }
  /** The first phrase of a deny list that a text contains, as whole words; '' when none. Same rule as the server's. */
  function denyMatch(text, phrases) {
    const words = function (s) { return (lower(s).match(/[a-z0-9+#.'\u2019-]+/g) || []).join(' '); };
    const flat = words(text);
    const hit = list(phrases).find(function (ph) {
      const want = words(ph);
      return want && new RegExp('(^|[^a-z0-9])' + want.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?![a-z0-9])').test(flat);
    });
    return hit ? String(hit).trim() : '';
  }
  /** Lines of the profile that match its deny list: [{id, text, phrase}]. */
  function denied(p) {
    const out = [], deny = list(p && p.deny);
    if (!deny.length) return out;
    function see(id, text) { const ph = denyMatch(text, deny); if (ph) out.push({ id: id, text: String(text), phrase: ph }); }
    see('summary', p.summary);
    list(p.headlines).concat(list(p.competencies)).forEach(function (x) { see(x.id, x.text); });
    list(p.roles).concat(list(p.projects)).forEach(function (r) { list(r.bullets).forEach(function (b) { see(b.id, b.text); }); });
    list(p.skills).forEach(function (s) { see(s.id, s.name); });
    return out;
  }
  function same(a, b) { return lower(a).replace(/\s+/g, ' ').trim() === lower(b).replace(/\s+/g, ' ').trim(); }
  const MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
  /** 'Mar 2021' and 'March 2021' as '2021-03', the way the profile writes a month; anything else unchanged. */
  function monthForm(v) {
    const m = /^([A-Za-z]{3})[a-z]*\.?,? (\d{4})$/.exec(String(v || '').trim());
    const i = m ? MONTHS.indexOf(m[1].toLowerCase()) : -1;
    return i < 0 ? String(v || '').trim() : m[2] + '-' + (i < 9 ? '0' : '') + (i + 1);
  }
  /** What a newly read resume would add or change, as a list of separate proposals. Nothing is applied here.
      Each proposal: {key, kind, label, detail} plus what applyMerge needs. */
  function mergePlan(profile, draft) {
    const plan = [];
    const pc = profile.contact || {}, dc = (draft && draft.contact) || {};
    ['name', 'email', 'phone', 'location'].forEach(function (k) {
      const v = String(dc[k] || '').trim();
      if (v && !same(v, pc[k])) plan.push({ key: 'contact.' + k, kind: 'contact', field: k, value: v,
        label: (String(pc[k] || '').trim() ? 'Change ' : 'Set ') + k + ' to "' + v + '"', detail: String(pc[k] || '').trim() ? 'Now: ' + pc[k] : '' });
    });
    const ds = String((draft && draft.summary) || '').trim();
    if (ds && !same(ds, profile.summary)) plan.push({ key: 'summary', kind: 'summary', value: ds, label: 'Replace the summary', detail: ds });
    list(draft && draft.roles).forEach(function (r, i) {
      const old = list(profile.roles).find(function (o) { return same(o.company, r.company) && same(o.title, r.title); });
      if (!old) {
        plan.push({ key: 'role.' + i, kind: 'role', role: r, label: 'Add the role ' + ([r.title, r.company].filter(Boolean).join(' at ') || '(untitled)'),
                    detail: list(r.bullets).length + (list(r.bullets).length === 1 ? ' bullet' : ' bullets') });
        return;
      }
      ['start', 'end', 'location'].forEach(function (k) {
        const v = k === 'location' ? String(r[k] || '').trim() : monthForm(r[k]);
        if (v && !same(v, monthForm(old[k]))) plan.push({ key: 'role.' + i + '.' + k, kind: 'role-field', roleId: old.id, field: k, value: v,
          label: 'In ' + old.title + ' at ' + old.company + ': ' + (String(old[k] || '').trim() ? 'change ' : 'set ') + k + ' to ' + v, detail: String(old[k] || '').trim() ? 'Now: ' + old[k] : '' });
      });
      list(r.bullets).forEach(function (b, j) {
        if (!String(b.text || '').trim() || list(old.bullets).some(function (ob) { return same(ob.text, b.text); })) return;
        plan.push({ key: 'role.' + i + '.b' + j, kind: 'bullet', roleId: old.id, text: b.text.trim(), label: 'Add a bullet to ' + old.title + ' at ' + old.company, detail: b.text.trim() });
      });
    });
    list(draft && draft.skills).forEach(function (s, i) {
      if (!String(s.name || '').trim() || list(profile.skills).some(function (o) { return same(o.name, s.name); })) return;
      plan.push({ key: 'skill.' + i, kind: 'skill', name: s.name.trim(), category: s.category || '', label: 'Add the skill ' + s.name.trim(), detail: '' });
    });
    list(draft && draft.education).forEach(function (e, i) {
      if (list(profile.education).some(function (o) { return same(o.school, e.school) && same(o.degree, e.degree); })) return;
      plan.push({ key: 'edu.' + i, kind: 'education', entry: e, label: 'Add education: ' + [e.degree, e.school].filter(Boolean).join(', '), detail: [e.location, e.status].filter(Boolean).join(', ') });
    });
    list(draft && draft.headlines).forEach(function (h, i) {
      if (!String(h.text || '').trim() || list(profile.headlines).some(function (o) { return same(o.text, h.text); })) return;
      plan.push({ key: 'headline.' + i, kind: 'headline', text: h.text.trim(), label: 'Add the headline "' + h.text.trim() + '"', detail: '' });
    });
    list(draft && draft.projects).forEach(function (x, i) {
      if (!String(x.name || '').trim()) return;
      const old = list(profile.projects).find(o => same(o.name, x.name));
      if (old) {
        list(x.bullets).forEach(function (b, j) {
          if (!String(b.text || '').trim() || list(old.bullets).some(ob => same(ob.text, b.text))) return;
          plan.push({ key: 'project.' + i + '.b' + j, kind: 'bullet', projectId: old.id, text: b.text.trim(),
            label: 'Add a bullet to ' + old.name, detail: b.text.trim() });
        });
        return;
      }
      plan.push({ key: 'project.' + i, kind: 'project', project: x, label: 'Add the project ' + x.name.trim(),
                  detail: list(x.bullets).length + (list(x.bullets).length === 1 ? ' bullet' : ' bullets') });
    });
    list(draft && draft.stories).forEach(function (x, i) {
      if (!String(x.text || '').trim() || list(profile.stories).some(function (o) { return same(o.text, x.text); })) return;
      plan.push({ key: 'story.' + i, kind: 'story', story: x, label: 'Add the note "' + String(x.title || 'Story').trim() + '"', detail: x.text.trim() });
    });
    list(draft && draft.deny).forEach(function (t, i) {
      if (!String(t || '').trim() || list(profile.deny).some(function (o) { return same(o, t); })) return;
      plan.push({ key: 'deny.' + i, kind: 'deny', text: String(t).trim(), label: 'Add "' + String(t).trim() + '" to Not true of me', detail: '' });
    });
    // claims and deny patterns from a claims.json go to the fact ledger; what is there already is never removed
    const lg = (draft && draft.ledger) || {};
    if (list(lg.claims).length) plan.push({ key: 'ledger.claims', kind: 'ledger', part: 'claims', items: list(lg.claims),
      label: 'Add ' + list(lg.claims).length + (list(lg.claims).length === 1 ? ' claim' : ' claims') + ' to your fact ledger',
      detail: 'Claims already in the ledger are kept as they are.' });
    if (list(lg.deny).length) plan.push({ key: 'ledger.deny', kind: 'ledger', part: 'deny', items: list(lg.deny),
      label: 'Add ' + list(lg.deny).length + (list(lg.deny).length === 1 ? ' deny pattern' : ' deny patterns') + ' to your fact ledger',
      detail: 'A line that matches one is never tailored in and never printed.' });
    // a knowledge base's bullet bank is held on the server until this is applied and saved
    const bk = draft && draft.bank_import;
    if (bk && typeof bk.token === 'string' && bk.count > 0) plan.push({ key: 'bank', kind: 'bank', token: bk.token, count: bk.count,
      label: 'Add ' + bk.count + (bk.count === 1 ? ' line' : ' lines') + ' to your bullet bank',
      detail: 'Lines already in the bank are kept; a line is kept once.' });
    return plan;
  }
  /** A copy of the profile with the accepted proposals applied. Existing ids never change; new items get new ids. */
  function applyMerge(profile, plan, acceptedKeys) {
    const p = clone(profile), taken = {};
    const yes = {};
    list(acceptedKeys).forEach(function (k) { yes[k] = 1; });
    list(plan).forEach(function (x) {
      if (!yes[x.key]) return;
      if (x.kind === 'contact') p.contact[x.field] = x.value;
      else if (x.kind === 'summary') p.summary = x.value;
      else if (x.kind === 'role') {
        const rid = newId(p, 'role', taken);
        p.roles.push({ id: rid, company: x.role.company || '', title: x.role.title || '', start: x.role.start || '', end: x.role.end || '',
          location: x.role.location || '', bullets: list(x.role.bullets).filter(function (b) { return String(b.text || '').trim(); }).map(function (b) {
            return { id: newId(p, rid + '-b', taken), text: b.text.trim(), flagship: b.flagship === true };
          }) });
        if (String(x.role.url || '').trim()) p.roles[p.roles.length - 1].url = x.role.url;
      } else if (x.kind === 'role-field') {
        const r = p.roles.find(function (o) { return o.id === x.roleId; });
        if (r) r[x.field] = x.value;
      } else if (x.kind === 'bullet' && x.projectId) {
        const project = p.projects.find(o => o.id === x.projectId);
        if (project) project.bullets.push({ id: newId(p, project.id + '-b', taken), text: x.text });
      } else if (x.kind === 'bullet') {
        const r = p.roles.find(function (o) { return o.id === x.roleId; });
        if (r) r.bullets.push({ id: newId(p, r.id + '-b', taken), text: x.text, flagship: false });
      } else if (x.kind === 'skill') p.skills.push({ id: newId(p, 'skill', taken), name: x.name, category: x.category });
      else if (x.kind === 'education') {
        const e = { id: newId(p, 'edu', taken), school: x.entry.school || '', degree: x.entry.degree || '', start: x.entry.start || '', end: x.entry.end || '' };
        ['location', 'status'].forEach(function (k) { if (String(x.entry[k] || '').trim()) e[k] = x.entry[k]; });
        p.education.push(e);
      } else if (x.kind === 'story') { p.stories = list(p.stories); p.stories.push({ id: newId(p, 'story', taken), title: String(x.story.title || ''), text: x.story.text.trim(), tags: list(x.story.tags) }); }
      else if (x.kind === 'deny') { p.deny = list(p.deny); p.deny.push(x.text); }
      else if (x.kind === 'bank') p.bank_import = { token: x.token, count: x.count };
      else if (x.kind === 'ledger') { p.ledger = p.ledger || { claims: [], deny: [] }; p.ledger[x.part] = list(x.items); }
      else if (x.kind === 'headline') { p.headlines = list(p.headlines); p.headlines.push({ id: newId(p, 'headline', taken), text: x.text }); }
      else if (x.kind === 'project') {
        const pid = newId(p, 'project', taken);
        p.projects = list(p.projects);
        p.projects.push({ id: pid, name: x.project.name.trim(), url: x.project.url || '', bullets: list(x.project.bullets).filter(function (b) { return String(b.text || '').trim(); }).map(function (b) {
          return { id: newId(p, pid + '-b', taken), text: b.text.trim() };
        }) });
      }
    });
    return p;
  }

  // ---- "Is it working?" numbers ---------------------------------------------------

  /** [{source, count, last_added}] from the stored postings, largest first. */
  function perSource(postings) {
    const by = {};
    list(postings).forEach(function (p) {
      const k = p.source || 'unknown';
      const row = by[k] = by[k] || { source: k, count: 0, last_added: '' };
      row.count++;
      if (p.added_at && p.added_at > row.last_added) row.last_added = p.added_at;
    });
    return Object.keys(by).map(function (k) { return by[k]; }).sort(function (a, b) { return b.count - a.count || (a.source < b.source ? -1 : 1); });
  }
  /** Picks per week for the last `weeks` weeks, oldest first: [{start: 'YYYY-MM-DD', count}]. The pick day is the
      first 'picked' entry in an application's history. Weeks start on Monday. */
  function picksPerWeek(applications, now, weeks) {
    const n = weeks || 8;
    const d = new Date(now || Date.now());
    const monday = new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate() - ((d.getDay() + 6) % 7)));
    const out = [];
    for (let i = n - 1; i >= 0; i--) out.push({ start: new Date(monday.getTime() - i * 7 * DAY).toISOString().slice(0, 10), count: 0 });
    list(applications).forEach(function (a) {
      const first = list(a.history).find(function (h) { return h && h.status === 'picked'; });
      if (!first) return;
      const t = /^\d{4}-\d\d-\d\d$/.test(first.on || '') ? Date.parse(first.on + 'T00:00:00Z') : parseTime(first.on);
      if (t === null || isNaN(t)) return;
      const idx = out.length - 1 - Math.floor((monday.getTime() + 7 * DAY - 1 - t) / (7 * DAY));
      if (idx >= 0 && idx < out.length) out[idx].count++;
    });
    return out;
  }

  /** A posting link is used as a link only when it is plainly http: or https:; anything else ('' here) is shown as text. */
  function webLink(url) {
    const u = String(url || '').trim();
    return /^https?:\/\/[^\s\/]/i.test(u) && !/[\u0000-\u001f\s]/.test(u) ? u : '';
  }
  /** The word shown for a role family; the filter still works on the engine's own value. */
  function familyLabel(k) { return k === 'ambiguous' ? 'unclear' : String(k || ''); }
  /** Add an unplaced resume line to a role as a bullet. No role chosen, or an unknown one: null, and nothing changes. */
  function placeBullet(p, roleId, text) {
    if (!roleId || !String(text || '').trim()) return null;
    const out = clone(p);
    const r = (out.roles || []).filter(function (x) { return x.id === roleId; })[0];
    if (!r) return null;
    r.bullets = r.bullets || [];
    r.bullets.push({ id: newId(out, r.id + '-b'), text: String(text).trim(), flagship: false });
    return out;
  }

  /** Keep the person's unsaved Profile edits on top of a profile that changed on the server since the screen loaded
      it (an answer or a bullet saved from another panel). base: the copy the screen loaded; mine: the screen's copy
      with the edits; theirs: the profile as saved now. Item lists merge by id (role and project lines too): an item
      the person added is added, one they changed takes their change, one they deleted stays deleted, and anything
      the server added or changed that the person did not touch is kept. Returns {profile, conflicts}: conflicts
      names each place both sides changed differently, and then the profile must not be used. */
  const MERGE_LISTS = ['roles', 'skills', 'education', 'stories', 'answers', 'headlines', 'competencies', 'projects'];
  function mergeEdits(base, mine, theirs) {
    base = base || {}; mine = mine || {}; theirs = theirs || {};
    const conflicts = [];
    const out = clone(theirs);
    function same(a, b) { return JSON.stringify(a) === JSON.stringify(b); }
    function scalar(b, m, t, dst, k, where) {
      if (same(b[k], m[k])) return;   // not edited here: the saved value stands
      if (!same(b[k], t[k]) && !same(m[k], t[k])) { conflicts.push(where + k); return; }
      if (m[k] === undefined) delete dst[k]; else dst[k] = clone(m[k]);
    }
    function list(b, m, t, where, nested) {
      const id = function (x) { return x && x.id; };
      const bi = {}, mi = {}, ti = {};
      b.forEach(function (x) { bi[id(x)] = x; }); m.forEach(function (x) { mi[id(x)] = x; }); t.forEach(function (x) { ti[id(x)] = x; });
      let res = t.map(clone);
      b.forEach(function (x) {   // deleted here
        if (mi[id(x)]) return;
        if (!ti[id(x)]) return;
        if (same(ti[id(x)], x)) res = res.filter(function (y) { return id(y) !== id(x); });
        else conflicts.push(where + id(x));
      });
      m.forEach(function (x) {
        const k = id(x), was = bi[k], now = ti[k];
        if (!was) {   // added here
          if (!now) res.push(clone(x));
          else if (!same(now, x)) conflicts.push(where + k);
          return;
        }
        if (same(was, x) || same(now, x)) return;
        if (!now) { conflicts.push(where + k); return; }
        const at = res.findIndex(function (y) { return id(y) === k; });
        if (same(was, now)) { res[at] = clone(x); return; }
        if (!nested) { conflicts.push(where + k); return; }
        const merged = clone(now);
        Object.keys(Object.assign({}, was, x)).forEach(function (f) {
          if (f !== 'bullets') scalar(was, x, now, merged, f, where + k + '.');
        });
        merged.bullets = list(was.bullets || [], x.bullets || [], now.bullets || [], where + k + '.bullets.', false);
        res[at] = merged;
      });
      return res;
    }
    Object.keys(Object.assign({}, base, mine)).forEach(function (k) {
      if (MERGE_LISTS.indexOf(k) < 0) scalar(base, mine, theirs, out, k, '');
    });
    MERGE_LISTS.forEach(function (k) {
      if (!(k in base) && !(k in mine) && !(k in theirs)) return;
      out[k] = list(base[k] || [], mine[k] || [], theirs[k] || [], k + '.', k === 'roles' || k === 'projects');
    });
    return { profile: out, conflicts: conflicts };
  }

  /** The hash router's reading of a location hash: '#/name/arg' -> {name, arg}; no name is the New screen. */
  function parseHash(h) {
    const parts = String(h || '').replace(/^#\/?/, '').split('/');
    let arg = parts.slice(1).join('/');
    try { arg = decodeURIComponent(arg); } catch (e) { /* keep as written */ }
    return { name: parts[0] || 'new', arg: arg };
  }

  function reviewLines(unplaced) {
    return list(unplaced).filter(u => u.section !== 'Bullet bank');
  }

  return { mergeEdits: mergeEdits, parseHash: parseHash, reviewLines: reviewLines, webLink: webLink, familyLabel: familyLabel, placeBullet: placeBullet, MODES: MODES, MODE_LABEL: MODE_LABEL, clone: clone, splitList: splitList, parseTime: parseTime, ageDays: ageDays,
           ageLabel: ageLabel, agoLabel: agoLabel, defaultFilters: defaultFilters, cleanFilters: cleanFilters, salaryOf: salaryOf,
           applyFilters: applyFilters, activeCount: activeCount, facetCounts: facetCounts, splitNew: splitNew, sortRows: sortRows,
           money: money, runAction: runAction, readSources: readSources, parseBoardList: parseBoardList, allIds: allIds, newId: newId,
           moveItem: moveItem, moveBullet: moveBullet, citedBy: citedBy, profileProblems: profileProblems, mergePlan: mergePlan, denyMatch: denyMatch, denied: denied,
           applyMerge: applyMerge, perSource: perSource, picksPerWeek: picksPerWeek };
});
