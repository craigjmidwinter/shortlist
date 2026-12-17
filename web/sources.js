/* Sources: what you search for first, then each source with its switch, last fetch and count, then the optional
   company boards and a list import. Fetch now shows a result for each source. */
(function () {
  'use strict';
  const JK = window.JK, L = JK.lib, el = JK.el, api = JK.api, button = JK.button, action = JK.action, store = JK.store;
  const state = JK.state;
  // display names for the sources that fetch: the wired providers (core/postings.PROVIDERS) and the scraper sites
  // (sources/scrapers.SITES), and nothing else (tests/source_truth_test.py)
  const NAMES = { greenhouse: 'Greenhouse', lever: 'Lever', ashby: 'Ashby', indeed: 'Indeed' };
  function nameOf(id) { return NAMES[id] || id; }

  function historyImport() {
    const output = el('div', { role: 'status' });
    // answers over the length cap, kept in the data folder until edited (a reload or another browser lists them too)
    const capList = el('div', { id: 'over-cap-answers' });
    function kept() { return (state.review && state.review.over_cap) || []; }
    function editAnswer(item) {
      const rest = kept().filter(x => !(x.question === item.question && x.text === item.text));
      if (rest.length !== kept().length) JK.saveReview('over_cap', rest);
      state.answerDraft = { question: item.question, text: item.text };
      window.location.hash = '#/profile';
    }
    function drawSaved() {
      capList.textContent = '';
      const items = kept();
      if (!items.length) return;
      capList.appendChild(el('p', { text: 'Imported answers over the length cap, to shorten (' + items.length + '):' }));
      capList.appendChild(el('ul', {}, items.map(item => el('li', {}, [(item.file ? item.file + ' · ' : '') + item.question + ' ',
        el('button', { type: 'button', text: 'Edit', onclick: function () { editAnswer(item); } })]))));
    }
    drawSaved();
    function reportRows(result, onlyEdits) {
      const edits = new Map(result.over_cap.map(item => [item.detail, item]));
      const rows = result.details.map((text, index) => {
        const item = edits.get(index);
        if (!item) return onlyEdits ? null : el('li', { text });
        return el('li', {}, [text + ' ', el('button', { type: 'button', text: 'Edit', onclick: function () { editAnswer(item); } })]);
      }).filter(Boolean);
      if (rows.length) output.appendChild(el('ul', {}, rows));
    }
    const input = el('input', { type: 'file', multiple: 'multiple', accept: '.md,.json',
      onchange: function () { output.textContent = ''; } });
    const preview = el('button', { type: 'button', text: 'Preview markdown pipeline import', onclick: async function () {
      input.disabled = preview.disabled = true;
      output.textContent = 'Reading files…';
      try {
        const files = Object.create(null);
        for (const file of input.files) {
          if (file.name in files) throw new Error('Choose each file only once.');
          files[file.name] = await file.text();
        }
        const r = await api('POST', '/api/import-history/preview', { files });
        if (!r.ok) throw new Error(r.body.error);
        output.textContent = '';
        for (const counts of [r.body.counts, r.body.statuses]) {
          output.appendChild(el('p', { text: Object.entries(counts).map(([k, v]) => k + ': ' + v).join(' · ') }));
        }
        for (const [group, counts] of Object.entries(r.body.groups)) {
          output.appendChild(el('p', { text: group + ' — ' + Object.entries(counts).map(([k, v]) => k + ': ' + v).join(' · ') }));
        }
        reportRows(r.body, false);
        const confirm = el('button', { type: 'button', text: 'Confirm markdown pipeline import', onclick: async function () {
          input.disabled = preview.disabled = confirm.disabled = true;
          const saved = await api('POST', '/api/import-history/apply', { files, token: r.body.token });
          if (saved.ok) {
            const profile = await api('GET', '/api/profile');
            if (profile.ok) { state.profile = profile.body; state.profileRev = profile.revision; }
            state.list.loaded = false;
            JK.loadPostings(true);
            output.textContent = (saved.body.note || 'Imported ' + saved.body.counts.new + ' new. Backup saved in ' + saved.body.backup) +
              (profile.ok ? '' : ' — Reload before editing your profile.');
            reportRows(saved.body, true);
            await JK.loadReview();
            drawSaved();
          } else output.textContent = saved.body.error;
          input.disabled = preview.disabled = false;
        } });
        output.appendChild(confirm);
      } catch (error) {
        output.textContent = error.message;
      } finally {
        input.disabled = preview.disabled = false;
      }
    } });
    return el('details', { 'class': 'panel' }, [el('summary', { text: 'Markdown pipeline import' }),
      el('label', { 'class': 'field' }, ['For a markdown pipeline import, choose pipeline.md with optional _interviews.json, fit-answers.json or standing-answers.md.', input]),
      preview, output, capList]);
  }

  function sourcesScreen() {
    const body = el('div', { id: 'sources-body' }, [JK.skeleton(5, 'Loading your sources…')]);
    JK.show(el('h1', { 'data-screen': 'sources', text: 'Sources' }),
      el('p', { 'class': 'muted', text: 'Where postings come from. Every source is off until you turn it on, and each fetch is a plain read of a public job board. Nothing is ever submitted.' }),
      body);
    let gone = false;
    JK.cleanup = function () { gone = true; };

    async function load() {
      const r = await api('GET', '/api/settings/sources');
      if (gone) return;
      body.textContent = '';
      if (!r.ok) return body.appendChild(JK.errorBox(r.body.error || 'Could not load the settings.', load));
      build(L.readSources(r.body), r.body);
    }

    function build(info, raw) {
      const local = store.get('jobkit-search', null) || {};
      const serverKw = info.keywords;
      const kwv = serverKw || { keywords: Array.isArray(local.keywords) ? local.keywords : [], location: local.location || '', remote: local.remote !== false, max_age_days: local.max_age_days || null };
      const kw = el('textarea', { id: 'src-keywords', rows: '3' });
      kw.value = kwv.keywords.join('\n');
      const loc = el('input', { type: 'text', id: 'src-location', autocomplete: 'off' });
      loc.value = kwv.location || '';
      const remote = el('input', { type: 'checkbox', id: 'src-remote' });
      remote.checked = !!kwv.remote;
      const maxAge = el('input', { type: 'number', id: 'src-max-age', min: '1', max: '365', inputmode: 'numeric' });
      maxAge.value = kwv.max_age_days ? String(kwv.max_age_days) : '';
      function searchNow() { return { keywords: L.splitList(kw.value), location: loc.value.trim(), remote: remote.checked, max_age_days: parseInt(maxAge.value, 10) > 0 ? parseInt(maxAge.value, 10) : null }; }
      const kwNote = el('span', { role: 'status', 'class': 'muted' });

      const rows = info.sources.map(function (s) {
        const on = el('input', { type: 'checkbox', role: 'switch', id: 'enabled-' + s.source });
        on.checked = s.enabled;
        if (s.module) on.disabled = true;
        const boards = s.is_board ? el('input', { type: 'text', id: 'boards-' + s.source, autocomplete: 'off', spellcheck: 'false', placeholder: 'examplecorp, samplelabs' }) : null;
        if (boards) boards.value = s.boards.join(', ');
        const facts = el('span', { 'class': 'muted src-facts' });
        const result = el('span', { 'class': 'src-result', role: 'status' });
        const row = { s: s, on: on, boards: boards, facts: facts, result: result };
        const kids = [el('label', { 'class': 'switch' }, [on, el('span', { 'class': 'src-name', text: nameOf(s.source) })]), facts, result];
        if (boards) kids.push(el('label', { 'class': 'field' }, [el('span', { text: 'Company board names for ' + nameOf(s.source) + ', separated by commas' }), boards]));
        if (s.needs_key) kids.push(el('p', { 'class': 'caution', text: 'This source needs its own key in the environment before it can run.' }));
        if (s.error) kids.push(el('p', { 'class': 'caution', text: 'Last fetch: ' + s.error }));
        row.node = el('li', { 'class': 'source', 'data-source': s.source }, kids);
        return row;
      });
      function paintFacts() {
        const per = {};
        L.perSource(state.postings.all || []).forEach(function (x) { per[x.source] = x; });
        rows.forEach(function (row) {
          const s = row.s, bits = [];
          if (s.last_fetch) bits.push('last fetch ' + (L.agoLabel(s.last_fetch, Date.now()) || s.last_fetch));
          if (typeof s.added === 'number') bits.push(s.added + ' new last time');
          if (state.postings.byId) bits.push((per[s.source] ? per[s.source].count : 0) + ' postings stored');
          row.facts.textContent = bits.join(' · ');
        });
      }
      function collect() {
        const out = rows.map(function (row) {
          const o = { source: row.s.source, enabled: row.on.checked };
          if (row.boards) o.boards = L.splitList(row.boards.value);
          return o;
        });
        if (!info.wrapped) return out.filter(function (o) { return 'boards' in o; });
        const o = Object.assign({}, raw, { sources: out });
        if (serverKw) o.keywords = searchNow();
        return o;
      }
      function saveLocal() {
        const s = searchNow();
        store.set('jobkit-search', s);
        const def = L.cleanFilters(store.get('jobkit-filters-default', null));
        def.keywords = s.keywords; def.maxAgeDays = s.max_age_days;
        store.set('jobkit-filters-default', def);
        if (state.filters) { state.filters.keywords = s.keywords; state.filters.maxAgeDays = s.max_age_days; }
      }
      function save(sig) { saveLocal(); return api('PUT', '/api/settings/sources', collect(), sig); }

      const msg = el('span', { id: 'boards-status', role: 'status', 'class': 'muted' });
      const saveBtn = button('Save', { id: 'boards-save' }, function () {
        action(saveBtn, { busy: 'Saving…', run: save, done: function () { msg.textContent = ' Saved.'; kwNote.textContent = ''; } });
      });
      const fetchBtn = button('Fetch now', { id: 'boards-fetch', 'class': 'primary' }, function () {
        msg.textContent = '';
        const running = rows.filter(function (row) { return row.on.checked && (!row.boards || L.splitList(row.boards.value).length); });
        rows.forEach(function (row) { row.result.textContent = ''; row.result.className = 'src-result'; row.result.removeAttribute('aria-busy'); });
        if (!running.length) { JK.showError(fetchErr, 'No source is on yet. Turn one on' + (rows.some(function (r) { return r.boards; }) ? ' and give it at least one company board name' : '') + ', then fetch.'); return; }
        action(fetchBtn, { busy: 'Fetching…', timeout: 300000, host: fetchErr,
          run: async function (sig) {
            const p = await save(sig);
            if (!p.ok) return p;
            running.forEach(function (row) { row.result.textContent = 'Fetching…'; row.result.className = 'src-result muted'; row.result.setAttribute('aria-busy', 'true'); });
            return api('POST', '/api/sources/refresh', { search: searchNow() }, sig);
          },
          failed: function () { rows.forEach(function (row) { row.result.textContent = ''; row.result.removeAttribute('aria-busy'); }); },
          done: function (b) {
            let added = 0;
            const by = {};
            (b.sources || []).forEach(function (x) { by[x.source] = x; });
            rows.forEach(function (row) {
              const x = by[row.s.source];
              row.result.removeAttribute('aria-busy');
              if (!x) { row.result.textContent = ''; return; }
              if (!x.ran) { row.result.className = 'src-result muted'; row.result.textContent = 'off'; return; }
              added += x.added || 0;
              row.result.className = 'src-result ' + (x.error ? 'caution' : 'ok');
              row.result.textContent = x.error ? (x.added ? x.added + ' new, then: ' : '') + x.error : x.added + ' new';
            });
            msg.textContent = ' Fetched: ' + added + ' new ' + (added === 1 ? 'posting' : 'postings') + '.';
            JK.loadPostings(true).then(function () { if (!gone) paintFacts(); });
            JK.loadList();
          } });
      });
      const fetchErr = el('p', { 'class': 'inline-error', role: 'alert', hidden: 'hidden' });

      const importText = el('textarea', { id: 'import-text', rows: '4', spellcheck: 'false', placeholder: 'One company job board link per line' });
      const importNote = el('p', { id: 'import-note', role: 'status', 'class': 'muted' });
      const importBtn = button('Read the list', { id: 'import-go' }, function () {
        const got = L.parseBoardList(importText.value);
        const said = [];
        rows.forEach(function (row) {
          const names = got[row.s.source] || [];
          if (!row.boards || !names.length) return;
          const merged = L.splitList(row.boards.value + ',' + names.join(','));
          const fresh = merged.length - L.splitList(row.boards.value).length;
          row.boards.value = merged.join(', ');
          said.push(fresh + ' added to ' + nameOf(row.s.source));
        });
        importNote.textContent = (said.length ? said.join('; ') + '. Check the names above, then press Save or Fetch now.' : 'No board link was recognised.') +
          (got.unknown.length ? ' Could not read: ' + got.unknown.slice(0, 5).join(', ') + (got.unknown.length > 5 ? ' and ' + (got.unknown.length - 5) + ' more' : '') + '.' : '');
      });

      const kwRows = rows.filter(function (r) { return !r.s.is_board; }), boardRows = rows.filter(function (r) { return r.s.is_board; });
      body.appendChild(el('section', { 'class': 'panel', id: 'src-search', 'aria-labelledby': 'h-search' }, [
        el('h2', { id: 'h-search', text: 'What you search for' }),
        el('div', { 'class': 'two' }, [
          el('label', { 'class': 'field' }, [el('span', { text: 'Keywords, one per line' }), kw]),
          el('div', {}, [
            el('label', { 'class': 'field' }, [el('span', { text: 'Location' }), loc]),
            el('label', { 'class': 'check' }, [remote, el('span', { text: ' Remote is fine' })]),
            el('label', { 'class': 'field narrow' }, [el('span', { text: 'Max age of a posting, in days' }), maxAge])])]),
        el('p', { 'class': 'muted', id: 'src-search-note', text: serverKw || kwRows.length
          ? 'Keyword sources search with these. Save, then Fetch now.'
          : 'Enable a scraper in Modules to search with these settings. They are kept in this browser, and the keywords and max age are the default filter on your list.' }),
        serverKw ? null : el('p', {}, [button('Save as my list’s default filter', { id: 'src-search-save', 'class': 'small' }, function () { saveLocal(); kwNote.textContent = ' Saved in this browser.'; }), kwNote])
      ]));
      body.appendChild(el('section', { 'class': 'panel', id: 'src-keyword', 'aria-labelledby': 'h-kw' }, [
        el('h2', { id: 'h-kw', text: 'Keyword sources' }),
        kwRows.length ? el('ul', { 'class': 'sources' }, kwRows.map(function (r) { return r.node; }))
          : el('p', { 'class': 'muted', id: 'no-keyword-sources', text: 'No keyword modules are on. Company boards below work today, and + Add on the list takes a pasted posting or a link.' })
      ]));
      body.appendChild(historyImport());
      body.appendChild(el('section', { 'class': 'panel', id: 'src-boards', 'aria-labelledby': 'h-boards' }, [
        el('h2', { id: 'h-boards', text: 'Company boards (optional)' }),
        el('p', { 'class': 'muted', text: 'Follow named companies. A board name is the last part of the company’s job board address. No company list ships with the app.' }),
        el('ul', { 'class': 'sources' }, boardRows.map(function (r) { return r.node; })),
        el('details', { id: 'import-box' }, [el('summary', { text: 'Import a list of board links' }),
          el('label', { 'class': 'field' }, [el('span', { text: 'Paste links to company job boards on Greenhouse, Lever or Ashby. The board names are read from the links; nothing is fetched until you press Fetch now.' }), importText]),
          el('p', {}, [importBtn]), importNote])
      ]));
      body.appendChild(el('p', { 'class': 'actions sticky-actions' }, [fetchBtn, saveBtn, msg]));
      body.appendChild(fetchErr);
      paintFacts();
      JK.loadPostings().then(function () { if (!gone) paintFacts(); });
    }
    load();
  }

  JK.route('sources', sourcesScreen);
})();
