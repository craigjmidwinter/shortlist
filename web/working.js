/* "Is it working?": a short health page. Each line is checked when the page opens; nothing here changes anything. */
(function () {
  'use strict';
  const JK = window.JK, L = JK.lib, el = JK.el, api = JK.api, button = JK.button, action = JK.action;
  const state = JK.state, list = state.list;

  function workingScreen() {
    let gone = false;
    const checks = el('ul', { id: 'checks', 'class': 'checks' });
    const perSource = el('div', { id: 'per-source' }, [JK.skeleton(3, 'Counting postings…')]);
    const perWeek = el('div', { id: 'per-week' }, [JK.skeleton(3, 'Counting picks…')]);
    function check(id, label) {
      const mark = el('span', { 'class': 'mark', 'aria-hidden': 'true', text: '…' });
      const text = el('span', { text: label + ': checking…' });
      const extra = el('span', { 'class': 'check-extra' });
      const li = el('li', { id: 'check-' + id, 'aria-busy': 'true' }, [mark, text, extra]);
      checks.appendChild(li);
      return function (ok, sentence) {
        li.removeAttribute('aria-busy');
        li.className = ok === true ? 'good' : ok === false ? 'bad' : 'neutral';
        mark.textContent = ok === true ? '✓' : ok === false ? '✗' : '–';
        text.textContent = (ok === true ? 'Working. ' : ok === false ? 'Not working. ' : '') + sentence;
        return extra;
      };
    }
    const cApp = check('app', 'The app'), cProfile = check('profile', 'Your profile'), cProvider = check('provider', 'The provider'), cList = check('list', 'The ranked list');

    api('GET', '/api/modules').then(function (r) {
      if (gone || !r.ok) return;
      r.body.modules.forEach(function (m) {
        if (m.enabled && m.note) check(m.id, m.title)(null, m.title + ' — ' + m.note);
      });
    });

    function table(id, caption, head, rowsData) {
      return el('table', { id: id, 'class': 'plain' }, [el('caption', { text: caption }),
        el('thead', {}, [el('tr', {}, head.map(function (h, i) { return el('th', { scope: 'col', 'class': i ? 'num' : '', text: h }); }))]),
        el('tbody', {}, rowsData.map(function (r) { return el('tr', {}, r.map(function (c, i) { return el(i ? 'td' : 'th', i ? { 'class': 'num', text: String(c) } : { scope: 'row', text: String(c) }); })); }))]);
    }
    function paintList() {
      if (gone) return;
      if (list.error && !list.loaded) return cList(false, list.error);
      if (!list.loaded) return;
      const c = JK.counts();
      const skipped = list.rows.length - c.fresh - c.picked;
      cList(true, list.rows.length + ' postings ranked: ' + c.fresh + ' new, ' + c.picked + ' picked, ' + skipped + ' skipped.' +
        (list.tookMs !== null ? ' The last ranking took ' + (list.tookMs / 1000).toFixed(1) + ' s.' : '') +
        (list.rankedAt && L.agoLabel(list.rankedAt, Date.now()) ? ' Updated ' + L.agoLabel(list.rankedAt, Date.now()) + '.' : ''));
    }
    function paintProvider() {
      if (gone) return;
      const p = state.provider;
      if (!p) return;
      const off = !p.kind || p.kind === 'off';
      const extra = cProvider(off ? (p.problem ? false : null) : null, off ? (p.problem ? p.problem : 'No provider is set. Ranking and filters work without one; tailoring needs one. ') : 'Set to ' + JK.providerLabel(p) + '. Press Test connection to check that it answers. ');
      extra.textContent = '';
      if (off) { extra.appendChild(el('a', { href: '#/provider', 'class': 'buttonlike small', text: 'Set a provider' })); return; }
      const out = el('span', { role: 'status' });
      const btn = button('Test connection', { 'class': 'small', id: 'working-test' }, function () {
        out.textContent = '';
        action(btn, { busy: 'Testing…', timeout: 70000, run: function (sig) { return api('POST', '/api/provider/test', {}, sig); },
          done: function (b) { cProvider(true, 'The provider answered in ' + b.seconds + ' s (' + JK.providerLabel(p) + '). ').appendChild(btn); } });
      });
      extra.appendChild(btn); extra.appendChild(out);
    }

    JK.show(el('h1', { 'data-screen': 'working', text: 'Is it working?' }),
      el('p', { 'class': 'muted', text: 'A quick check of each part, and two counts: postings fetched per source and picks per week.' }),
      checks,
      el('h2', { text: 'Postings fetched per source' }), perSource,
      el('h2', { text: 'Picks per week' }), perWeek);

    fetch('/api/health').then(function (r) { return r.json(); }).then(function (h) {
      if (gone) return;
      cApp(h && h.ok === true, h && h.ok ? 'The app answers on this computer.' : 'The app did not answer its health check.');
      if (h && h.old_data_folder) check('data-folder', 'Your data folder')(null, 'Shortlist is using your data folder from before it was called Shortlist (named job-search-kit). It keeps working as it is and is never moved; the app prints its full path when it starts.');
    },
      function () { if (!gone) cApp(false, 'The app cannot be reached. Check that it is still running.'); });
    const p = state.profile, probs = L.profileProblems(p), lost = JK.unplaced().length;
    const bullets = (p.roles || []).reduce(function (n, r) { return n + (r.bullets || []).length; }, 0);
    const pe = cProfile(probs.length || lost ? null : true, (p.contact.name || 'No name yet') + ': ' + (p.roles || []).length + ' roles, ' + bullets + ' bullets, ' + (p.skills || []).length + ' skills.' +
      (probs.length || lost ? ' ' + (probs.length + lost) + ' things to check. ' : ''));
    if (probs.length || lost) pe.appendChild(el('a', { href: '#/profile', 'class': 'buttonlike small', text: 'Review' }));
    paintProvider(); paintList();
    const offs = [JK.on('list', paintList), JK.on('provider', paintProvider)];
    JK.cleanup = function () { gone = true; offs.forEach(function (o) { o(); }); };
    if (!list.loaded && !list.loading) JK.loadList();

    JK.loadPostings(true).then(function (ok) {
      if (gone) return;
      perSource.textContent = '';
      if (!ok) return perSource.appendChild(JK.errorBox(state.postings.error, workingScreen));
      const rows = L.perSource(state.postings.all || []);
      if (!rows.length) return perSource.appendChild(el('p', { 'class': 'muted', text: 'No postings are stored yet.' }));
      perSource.appendChild(table('source-table', 'Stored postings by where they came from', ['Source', 'Postings', 'Last added'],
        rows.map(function (r) { return [r.source, r.count, L.agoLabel(r.last_added, Date.now()) || 'unknown']; })));
    });
    api('GET', '/api/applications').then(function (r) {
      if (gone) return;
      perWeek.textContent = '';
      if (!r.ok) return perWeek.appendChild(JK.errorBox(r.body.error || 'Could not load your picks.', workingScreen));
      const weeks = L.picksPerWeek(r.body.applications || [], Date.now(), 8);
      perWeek.appendChild(table('week-table', 'Postings you picked, by week (weeks start on Monday)', ['Week of', 'Picks'], weeks.map(function (w) { return [w.start, w.count]; })));
    });
  }

  JK.route('working', workingScreen);
})();
