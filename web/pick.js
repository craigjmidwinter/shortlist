/* My picks, and one pick's page: the tailored resume and cover note side by side, the lines the fact guard
   dropped, export to PDF and re-tailor. Every line of a draft cites the profile items it came from. */
(function () {
  'use strict';
  const JK = window.JK, L = JK.lib, el = JK.el, api = JK.api, button = JK.button, action = JK.action;
  const state = JK.state, list = state.list;
  const enc = encodeURIComponent;
  const TAILOR_TIMEOUT = 240000;   // tailoring, then the page fit measured on the rendered PDF
  /** The preview's style is allowed by this page's own policy nonce (one per page load, from the server's response).
      A preview the slot was not filled in for keeps no style rather than gaining any. */
  function withPageNonce(html) {
    const meta = typeof document.querySelector === 'function' && document.querySelector('meta[name="jobkit-style-nonce"]');
    const nonce = (meta && meta.getAttribute('content')) || '';
    return /^[A-Za-z0-9_-]{16,64}$/.test(nonce) ? html.replace('nonce="jobkit-page-nonce"', 'nonce="' + nonce + '"') : html;
  }

  function providerOff() { const p = state.provider; return !p || !p.kind || p.kind === 'off'; }
  function grow(ta) { ta.style.height = 'auto'; ta.style.height = (ta.scrollHeight + 2) + 'px'; }

  // ---- My picks ------------------------------------------------------------------------------------

  function picksScreen() {
    const box = el('div', { id: 'picks-list', 'class': 'cards' });
    const count = el('span', { 'class': 'muted', id: 'picks-count' });
    const drafts = {};   // id -> 'yes' | 'no' | 'error'
    function draftNote(id, host) {
      const u = state.ui[id];
      if (u && (u.phase === 'tailoring' || u.phase === 'tailor-error' || u.phase === 'picking')) return JK.paintRowStatus(host, JK.rowById(id), 'picks');
      host.hidden = false;
      host.removeAttribute('aria-busy');
      if (drafts[id] === 'yes') { host.className = 'pick-state ok'; host.textContent = '✓ tailored'; }
      else if (drafts[id] === 'no') { host.className = 'pick-state muted'; host.textContent = 'not tailored yet'; }
      else if (drafts[id] === 'error') { host.className = 'pick-state caution'; host.textContent = 'could not check the draft'; }
      else {
        host.className = 'pick-state muted'; host.textContent = 'checking the draft…'; host.setAttribute('aria-busy', 'true');
        api('GET', '/api/drafts/' + enc(id)).then(function (r) { drafts[id] = r.ok ? 'yes' : (r.body && /no draft/i.test(r.body.error || '') ? 'no' : 'error'); if (host.isConnected) draftNote(id, host); });
      }
    }
    function paint() {
      const rows = list.rows.filter(function (r) { return r.state === 'picked'; });
      box.textContent = '';
      count.textContent = list.loaded || list.fromSaved ? String(rows.length) : '';
      if (!rows.length) {
        if (list.loading && !list.loaded) return box.appendChild(JK.skeleton(3, 'Loading your picks…'));
        if (list.error) return box.appendChild(JK.errorBox(list.error, function () { JK.loadList(); }));
        box.appendChild(el('p', { id: 'empty-picks-page', 'class': 'empty', text: 'No picks yet. Open New and press Pick and tailor (p) on a posting you want.' }));
        return;
      }
      rows.forEach(function (r) {
        const days = L.ageDays(r, Date.now());
        const st = el('span', { role: 'status' });
        box.appendChild(el('article', { 'class': 'card pickcard', 'data-id': r.posting_id }, [
          el('h2', {}, [el('a', { href: '#/pick/' + enc(r.posting_id), text: (r.company || 'Unknown company') + ' · ' + (r.title || 'Untitled posting') })]),
          el('p', { 'class': 'muted' }, [el('span', { text: ['fit ' + r.score, (r.work_mode || {}).label, L.ageLabel(days)].filter(Boolean).join(' · ') + ' · ' }), st])
        ]));
        draftNote(r.posting_id, st);
      });
    }
    JK.show(
      el('div', { 'class': 'titleline' }, [el('h1', { 'data-screen': 'picks', text: 'My picks' }), count]),
      el('p', { 'class': 'muted', text: 'Each pick has a tailored resume and cover note to check and export. You apply by hand; record it under Applications.' }),
      box
    );
    const offs = [JK.on('list', paint), JK.on('rows', paint)];
    JK.cleanup = function () { offs.forEach(function (o) { o(); }); };
    paint();
  }

  // ---- Profile resume design -------------------------------------------------------------------------

  JK.resumeEditor = function resumeEditor() {
    let style, presets, rgb = '', pending, serial = 0, request;
    let debounce, slow, cover, saved, paperWidth = 816, latest = '', useDraft = false, exact = false;
    const summary = el('p', { 'class': 'muted' });
    const sample = el('p', { 'class': 'caution' });
    const download = button('Export template .json', {}, function () {
      const blob = new Blob([JSON.stringify(style, null, 2)], { type: 'application/json' });
      const a = el('a', { href: URL.createObjectURL(blob), download: 'resume-template.json' });
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    });
    const save = button('Save design for all jobs', { 'class': 'primary', disabled: 'disabled' }, () => paint(undefined, true));
    const warn = el('p', { id: 'layout-warning', role: 'status', 'class': 'caution' });
    const status = el('p', { role: 'status', 'aria-live': 'polite', 'class': 'muted' });
    const settings = el('fieldset', { 'class': 'style-controls' });
    const review = el('div', { 'class': 'actions' });
    const preview = el('div', { 'class': 'style-preview', tabindex: '0', 'aria-label': 'Resume preview' });
    const host = el('div');
    preview.appendChild(host);
    const revert = button('Revert', {}, function () {
      if (!saved || settings.disabled) return;
      style = JSON.parse(saved.style);
      rgb = saved.rgb;
      cover = saved.cover_layout;
      exactBox.checked = exact = saved.exact_size;
      photo.value = '';
      fields();
      paint();
    });
    const controls = el('div', { 'class': 'style-fields' });
    const coverGroup = el('fieldset');
    const file = el('input', { type: 'file', accept: '.json,application/json' });
    const url = el('input', { type: 'url', placeholder: 'Public HTTPS .json' });
    const photo = el('input', { type: 'file', accept: 'image/png' });
    // page fit may nudge the body size by up to 0.3 pt; "Exact size" keeps it as designed (spacing still moves)
    const exactBox = el('input', { type: 'checkbox', name: 'exact_size' });
    exactBox.onchange = () => { exact = exactBox.checked; title(); paint(); };
    const exactField = el('label', { 'class': 'field' }, [exactBox, el('span', { text: ' Exact size (page fit keeps the text size as designed)' })]);
    const label = (text, input) => el('label', { 'class': 'field' }, [el('span', { text: text }), input]);
    const node = el('details', { 'class': 'panel style-editor' }, [
      el('summary', { text: 'Resume design' }),
      el('p', { 'class': 'muted', text: 'Used for every tailored resume.' }),
      sample, status, save, revert, review, summary, exactField, el('div', { 'class': 'style-grid' }, [settings, preview])
    ]);
    function payload() {
      if (!style) return {};
      return { style: JSON.stringify(style), cover_layout: cover, rgb: style.image === 'off' ? '' : rgb, exact_size: exact };
    }
    function risk(s) {
      warn.textContent = s.image !== 'off' && !rgb ? 'Choose a local PNG to include a picture.' : s.layout === 'two-column' || s.image !== 'off' ?
        'Two-column layouts can be misread by applicant-tracking systems. Pictures may also affect parsing.' : '';
    }
    function resize() { host.style.zoom = Math.min(1, (preview.clientWidth - 2) / paperWidth); }
    function showPages(b) {
      const frames = [];
      for (let i = 0; i < b.pages; i++) {
        const frame = el('iframe', { sandbox: '', title: 'Resume preview, page ' + (i + 1) });
        frame.style.width = (b.width - 2 * b.side) + 'pt';
        frame.style.height = (b.height - 72) + 'pt';
        frame.srcdoc = withPageNonce(b.html).replace('transform:translateX(0%)', 'transform:translateX(-' + (100 * i) + '%)');
        const paper = el('div', { 'class': 'preview-paper' }, [frame]);
        paper.style.padding = '36pt ' + b.side + 'pt';
        paper.style.width = b.width + 'pt';
        frames.push(paper);
      }
      paperWidth = b.width * 4 / 3;
      host.replaceChildren(...frames);
      resize();
      summary.textContent = (b.estimated ? 'Estimated · ' : '') + b.pages + (b.pages === 1 ? ' page' : ' pages') +
        (b.fill == null ? '' : ' · page ' + b.pages + ' ' + b.fill + '% full') +
        (b.fit && b.fit.notice ? ' · ' + b.fit.notice : '');
    }
    function dirty() { return !!saved && JSON.stringify(payload()) !== JSON.stringify(saved); }
    const observer = new ResizeObserver(resize);
    function title() {
      const name = Object.keys(presets).find(k => JSON.stringify(presets[k]) === JSON.stringify(style)) || 'Custom';
      node.firstChild.textContent = 'Resume design · ' + name + (dirty() ? ' •' : '');
      if (name === 'Classic' && !dirty()) node.firstChild.textContent += ' (default)';
      return name;
    }
    async function paint(source, saving = false) {
      clearTimeout(debounce);
      clearTimeout(slow);
      const seq = ++serial;
      if (request) request.abort();
      request = new AbortController();
      download.disabled = save.disabled = true;
      preview.setAttribute('aria-busy', 'true');
      const importing = source !== undefined;
      slow = setTimeout(function () {
        if (seq !== serial) return;
        host.style.opacity = '0.6';
        status.textContent = 'Updating preview…';
      }, 150);
      review.replaceChildren();
      status.removeAttribute('data-error');
      settings.querySelectorAll?.('[aria-invalid]').forEach(n => { n.removeAttribute('aria-invalid'); n.setCustomValidity(''); });
      pending = null;
      settings.disabled = importing || saving;
      try {
        const data = importing ? { style: await JK.readTemplate(source) } : payload();
        if (seq !== serial) return;
        const r = await api('POST', '/api/resume-preview', Object.assign({ save: saving, sequence: seq, posting: useDraft ? latest : '', draft: useDraft }, data), request.signal);
        if (seq !== serial) return;
        if (!r.ok) {
          const key = /darker (ink|accent)/.exec(r.body.error);
          if (key) settings.querySelectorAll?.('[name=' + key[1] + ']').forEach(n => {
            n.setAttribute('aria-invalid', 'true');
            n.setCustomValidity(r.body.error);
          });
          throw Error(r.body.error);
        }
        const b = r.body;
        showPages(b);
        download.disabled = false;
        risk(b.style);
        save.disabled = importing;
        settings.disabled = importing;
        status.textContent = (saving ? 'Design saved for all jobs. ' : '') +
          'Preview updated, ' + b.pages + (b.pages === 1 ? ' page' : ' pages');

        if (!style) {
          presets = b.presets;
          cover = b.cover_layout;
          latest = b.latest;
          sample.textContent = b.sample ? 'Sample content. Add your profile to see your own.' : '';
          style = b.style;
          rgb = b.rgb || '';
          exactBox.checked = exact = !!b.exact_size;
          saved = payload();
          setup(b.covers);
        } else if (saving) {
          saved = payload();
          title();
        }
        if (importing) {
          pending = b.style;
          status.textContent = 'Preview only. Hidden sections include ' + (pending.hidden.join(', ') || 'none') +
            '. Applying clears any local picture.';
          review.append(button('Apply template', { 'class': 'primary' }, function () {
            style = pending;
            rgb = photo.value = '';
            fields();
            paint();
          }), button('Cancel', {}, () => paint()));
        }
      } catch (e) {
        if (seq !== serial) return;
        settings.disabled = false;
        status.setAttribute('data-error', 'true');
        status.textContent = e.message || 'Could not preview this design.';
        review.append(button('Retry', {}, () => paint(source, saving)));
      } finally {
        if (seq === serial) {
          clearTimeout(slow);
          host.style.opacity = '1';
          preview.removeAttribute('aria-busy');
        }
      }
    }
    function choose(values, current, change) {
      const input = el('select', {}, values.map(v => el('option', { value: v, text: v })));
      input.value = current;
      input.onchange = () => change(input.value);
      return input;
    }
    function fields() {
      controls.replaceChildren();
      const current = title();
      function radios(name, legend, values, selected, changeValue) {
        const inputs = values.map(v => {
          const radio = el('input', { type: 'radio', name, value: v });
          radio.checked = v === selected;
          radio.onchange = () => { if (radio.checked) changeValue(v); };
          return radio;
        });
        const group = el('fieldset', { role: 'radiogroup', 'aria-label': legend }, [
          el('legend', { text: legend }), ...inputs.map(r => {
            if (name !== 'preset') return el('label', {}, [r, r.value]);
            const s = presets[r.value];
            const thumb = el('span', { 'aria-hidden': 'true', 'class': 'design-thumb ' + s.layout }, [
              el('strong', { text: 'Aa' }), s.image !== 'off' ? el('span', { text: '●' }) : null]);
            thumb.style.color = s.accent;
            thumb.style.fontFamily = { sans: 'sans-serif', mono: 'monospace', system: 'system-ui' }[s.display] || 'serif';
            return el('label', {}, [r, thumb, r.value]);
          })]);
        return { group, inputs };
      }
      const preset = radios('preset', 'Start from', Object.keys(presets), current, function (name) {
        style = structuredClone(presets[name]);
        fields();
        controls.querySelector?.('input[name=preset]:checked')?.focus();
        paint();
      });
      const columns = radios('columns', 'Columns', ['single', 'two-column'], style.layout, value => {
        style.layout = value;
        sections();
        change();
      });
      function change(delayed = false) {
        const name = title();
        preset.inputs.forEach(r => { r.checked = r.value === name; });
        risk(style);
        if (!delayed) return paint();
        ++serial;
        if (request) request.abort();
        clearTimeout(slow);
        clearTimeout(debounce);
        preview.removeAttribute('aria-busy');
        host.style.opacity = '1';
        debounce = setTimeout(() => paint(), 300);
      }
      function choiceField(k, text, choices) {
        return label(text, choose(choices, style[k], v => {
          style[k] = v;
          change();
        }));
      }
      function input(k, text, type, attrs) {
        const n = el('input', Object.assign({ type: type }, attrs));
        n.value = style[k];
        n.checked = style[k] === true;
        n.name = k;
        const value = el('span', { text: text });
        function showValue() { if (type === 'number') value.textContent = text + ' · ' + n.value + ' pt'; }
        showValue();
        n.oninput = function () {
          style[k] = type === 'checkbox' ? n.checked : type === 'number' ? Number(n.value) : n.value;
          showValue();
          change(type !== 'checkbox');
        };
        return el('label', { 'class': 'style-line' }, [value, n]);
      }
      function colour(key, name) {
        const swatch = input(key, name, 'color');
        const hex = input(key, name + ' hex', 'text', { maxlength: 7 });
        const picker = swatch.children[1], field = hex.children[1];
        const pick = picker.oninput, type = field.oninput;
        picker.oninput = () => { field.value = picker.value; pick(); };
        field.oninput = () => { if (/^#[0-9a-f]{6}$/i.test(field.value)) picker.value = field.value; type(); };
        return el('div', {}, [swatch, hex]);
      }
      const rows = el('div');
      function sections() {
        rows.replaceChildren();
        style.order.forEach(function (key, i) {
          function toggle(k, text, inverse) {
            const box = el('input', { type: 'checkbox', 'aria-label': text + ' ' + key });
            box.checked = style[k].includes(key) !== inverse;
            box.onchange = function () {
              style[k] = box.checked !== inverse ? style[k].concat(key) : style[k].filter(x => x !== key);
              change();
            };
            return el('label', {}, [box, text]);
          }
          function move(step, text) {
            const dest = i + step;
            const btn = button(text, { 'class': 'small', 'aria-label': text + ' ' + key }, function () {
              style.order.splice(i, 1);
              style.order.splice(dest, 0, key);
              sections();
              rows.children[dest].querySelector('input').focus();
              change();
            });
            btn.disabled = dest < 0 || dest >= style.order.length;
            return btn;
          }
          rows.appendChild(el('div', { 'class': 'style-line' }, [toggle('hidden', key, true),
            style.layout === 'two-column' ? toggle('sidebar', 'Side', false) : null,
            move(-1, 'Move up'), move(1, 'Move down')]));
        });
      }
      sections();
      const fonts = ['sans', 'system', 'serif', 'mono'];
      controls.append(preset.group, columns.group,
        choiceField('body', 'Body font', fonts), choiceField('display', 'Heading font', fonts),
        choiceField('spacing', 'Spacing', ['compact', 'normal', 'roomy']),
        input('size', 'Body', 'number', { min: 9.5, max: 12, step: 0.1 }),
        input('nameSize', 'Name', 'number', { min: 16, max: 30 }),
        colour('ink', 'Text'), colour('accent', 'Accent'),
        input('rules', 'Heading rules', 'checkbox'), input('caps', 'Uppercase headings', 'checkbox'),
        input('markers', 'Bullet marks', 'checkbox'),
        el('h3', { text: 'Visible sections' }), rows, choiceField('image', 'Header picture', ['off', 'circle', 'square']));
      coverGroup.replaceChildren(el('legend', { text: 'Cover letter' }),
        label('Cover letter layout', choose(covers, cover, v => { cover = v; change(); })));
    }
    photo.onchange = async function () {
      const f = photo.files[0];
      if (!f) return;
      try {
        if (f.size > 2097152) throw Error('Choose a PNG up to 2 MiB.');
        const bytes = new DataView(await f.slice(0, 24).arrayBuffer());
        if (bytes.byteLength < 24 || bytes.getUint32(0) !== 0x89504e47 || bytes.getUint32(4) !== 0x0d0a1a0a ||
            bytes.getUint32(12) !== 0x49484452 || Math.max(bytes.getUint32(16), bytes.getUint32(20)) > 2048)
          throw Error('Choose a PNG up to 2048 pixels on each side.');
        const bitmap = await createImageBitmap(f);
        const side = Math.min(bitmap.width, bitmap.height);
        const ctx = el('canvas', { width: 160, height: 160 }).getContext('2d');
        ctx.fillStyle = 'white';
        ctx.fillRect(0, 0, 160, 160);
        ctx.drawImage(bitmap, (bitmap.width - side) / 2, (bitmap.height - side) / 2, side, side, 0, 0, 160, 160);
        bitmap.close();
        if (photo.files[0] !== f) return;
        rgb = JK.toBase64(ctx.getImageData(0, 0, 160, 160).data.filter((_, i) => i % 4 !== 3).buffer);
        if (style.image === 'off') style.image = 'circle';
        fields();
        paint();
      } catch (e) {
        if (photo.files[0] !== f) return;
        photo.value = '';
        status.textContent = e.message;
      }
    };
    let covers;
    function setup(layouts) {
      covers = layouts;
      if (latest) settings.append(label('Preview with', choose(['Profile', 'Latest draft'], 'Profile', value => {
        useDraft = value === 'Latest draft';
        paint();
      })));
      fields();
      settings.append(controls, label('Local PNG · 2 MiB, up to 2048 × 2048', photo),
        button('Remove picture', {}, function () { rgb = photo.value = ''; style.image = 'off'; fields(); paint(); }),
        coverGroup, el('h3', { text: 'Share design' }),
        download, el('p', { text: 'Only settings are shared. Your picture and resume stay local.' }),
        label('Preview local JSON', file), label('Public HTTPS JSON URL', url),
        button('Preview URL', {}, () => paint(url.value)));
      file.onchange = function () { if (file.files[0]) paint(file.files[0]); file.value = ''; };
    }
    node.ontoggle = function () {
      if (node.open) { observer.observe(preview); if (!style) paint(); }
      else observer.disconnect();
    };
    return { node: el('div', {}, [warn, node]), dirty, open() { node.open = true; },
      save() { if (!save.disabled) paint(undefined, true); },
      close: function () { clearTimeout(debounce); clearTimeout(slow); ++serial; if (request) request.abort(); observer.disconnect(); },
      refresh: function () { if (style && !pending) paint(); } };
  };

  function pickScreen(id) {
    const app = JK.main;
    app.className = 'wide pickpage';
    const head = el('h1', { 'data-screen': 'pick', text: 'Pick' });
    const badge = el('span', { id: 'pick-state', role: 'status', 'class': 'pick-state' });
    const body = el('div', { id: 'pick-body' }, [JK.skeleton(6, 'Loading the draft…')]);
    let dirty = false, gone = false;
    JK.dirty = function () { return dirty; };
    function posting() { return JK.rowById(id) || { posting_id: id, title: '', company: '' }; }
    function paintHead() {
      const p = posting();
      head.textContent = [p.company, p.title].filter(Boolean).join(' · ') || 'Pick';
    }
    function setBadge(text, cls, busy) {
      badge.textContent = text; badge.className = 'pick-state ' + (cls || 'muted');
      if (busy) badge.setAttribute('aria-busy', 'true'); else badge.removeAttribute('aria-busy');
    }

    function runTailor(btn, host) {
      return action(btn, { busy: 'Tailoring… this can take a minute', timeout: TAILOR_TIMEOUT, host: host,
        run: function (sig) {
          setBadge('tailoring…', 'muted', true);
          return api('POST', '/api/postings/' + enc(id) + '/tailor', { max_pages: JK.store.get('jobkit-third-page', false) ? 3 : 2 }, sig);
        },
        extra: function (reason) { return /provider/i.test(reason) ? [el('a', { href: '#/provider', 'class': 'buttonlike small', text: 'Open Provider' })] : []; },
        failed: function () { setBadge(body.querySelector('#draft') ? '✓ tailored' : 'not tailored yet', body.querySelector('#draft') ? 'ok' : 'muted'); },
        done: function (d) { dirty = false; JK.rowOps.setUi(id, null); showDraft(d); JK.announce('Tailored.'); } });
    }
    function exportBox() { return el('div', { id: 'export-box' }); }

    /** Fit questions: what the posting asks for that your profile shows little or nothing for. Each answer is
        saved in your profile, in your words, as evidence: it counts toward the fit at once and is printed only as a
        bullet you confirm ("Make this a bullet"). Skippable; the app never fills in an answer. Every text here is set
        with textContent. */
    function fitQuestions(onDraft) {
      const box = el('section', { id: 'fit-questions', 'class': 'panel', 'aria-labelledby': 'h-fitq' },
        [el('h2', { id: 'h-fitq', text: 'Questions to make you a better fit' }), JK.skeleton(2, 'Looking for gaps…')]);
      const base = '/api/postings/' + enc(id) + '/questions';
      function roleSelect(roles, value, label) {
        const sel = el('select', { 'class': 'fitq-role', 'aria-label': label },
          [el('option', { value: '', text: 'Not tied to one job: keep it in my profile only' })].concat(
            roles.map(function (r) { return el('option', { value: r.id, text: 'At ' + r.label }); })));
        sel.value = value || '';
        return sel;
      }
      function paint(v) {
        box.textContent = '';
        box.appendChild(el('h2', { id: 'h-fitq', text: 'Questions to make you a better fit' }));
        const qs = v.questions || [];
        if (!qs.length) box.appendChild(el('p', { 'class': 'muted', id: 'fitq-none', text: 'No open questions: every requirement this posting states is covered by your profile, answered or skipped.' }));
        else box.appendChild(el('p', { 'class': 'muted hint', text: 'Answer only what is true, in your own words. Your answer is saved in your profile as evidence: it counts toward the fit now, and reaches a resume only as a bullet you make from it and confirm. Skip anything that does not apply.' }));
        qs.forEach(function (q) {
          const ta = el('textarea', { rows: '2', 'class': 'fitq-text', maxlength: String(v.max_text || 300), 'aria-label': 'Your answer: ' + q.requirement });
          const sel = roleSelect(v.roles || [], q.role, 'Which job was this at?');
          const msg = el('p', { 'class': 'inline-error', role: 'alert', hidden: 'hidden' });
          const exits = q.exits || { never: 'I have never done that', enough: "That's all I have" };
          // the preselected job is the app's guess: it counts as "where" only once the person changes or confirms it
          let touched = false;
          sel.addEventListener('change', function () { touched = true; });
          function send(btn, exit, confirmRole) {
            const body = { row_id: q.row_id, text: ta.value, role: confirmRole || sel.value, role_confirmed: touched || !!confirmRole };
            if (exit) body.exit = exit;
            action(btn, { busy: 'Saving…', host: msg, timeout: 120000,
              run: function (sig) { return api('POST', base, body, sig); },
              done: function (b) {
                if (!b.saved) { JK.announce('One follow-up question.'); paint(b); return; }
                JK.announce('Answer saved to your profile' + (b.saved.state === 'partial' ? ', as partial.' : '.') + ' Make it a bullet to print it.');
                paint(b);
              } });
          }
          const save = button(q.follow_up ? 'Add to my answer' : 'Save answer', { 'class': 'primary small fitq-save' }, function () { send(save); });
          const enough = button(exits.enough, { 'class': 'small fitq-enough' }, function () { send(enough, 'enough'); });
          const offer = q.follow_up && q.offer ? button('Yes, at ' + q.offer.label, { 'class': 'small fitq-offer-yes' }, function () { send(offer, null, q.offer.id); }) : null;
          const skip = button('Skip', { 'class': 'small fitq-skip' }, function () {
            action(skip, { busy: 'Skipping…', host: msg, run: function (sig) { return api('POST', base + '/skip', { row_id: q.row_id }, sig); }, done: paint });
          });
          const never = button(exits.never, { 'class': 'small fitq-never' }, function () {
            action(never, { busy: 'Saving…', host: msg, run: function (sig) { return api('POST', base + '/skip', { row_id: q.row_id, exit: 'never' }, sig); }, done: paint });
          });
          const head = q.follow_up
            ? [el('p', { 'class': 'fitq-so-far' }, [el('span', { 'class': 'muted', text: 'You said: ' }), el('q', { text: q.so_far })]),
               el('p', { 'class': 'fitq-follow-up', text: q.follow_up_question }), el('p', { 'class': 'muted fitq-reason', text: q.reason })]
            : [el('p', { 'class': 'muted', text: q.question })];
          box.appendChild(el('div', { 'class': 'fitq', 'data-row': q.row_id, 'data-state': q.state || 'open' }, [
            el('p', {}, [el('b', { text: q.requirement }), el('span', { 'class': 'muted', text: q.hard ? '  (required)' : '  (nice to have)' })])]
            .concat(head).concat([
            el('p', { 'class': 'muted fitq-would-add', text: q.would_add || '' }),
            ta, el('label', { 'class': 'field' }, [el('span', { text: 'Where did you do this?' }), sel]),
            el('p', { 'class': 'actions' }, (offer ? [offer] : []).concat([save, enough, never, skip])), msg])));
        });
        answeredBefore(v);
        const ans = v.answers || [];
        if (ans.length) {
          box.appendChild(el('h3', { text: 'Your answers (' + ans.length + ')' }));
          box.appendChild(el('ul', { id: 'fitq-answers' }, ans.map(function (a) {
            const li = el('li', { 'data-answer': a.id });
            const msg = el('p', { 'class': 'inline-error', role: 'alert', hidden: 'hidden' });
            function view() {
              li.textContent = '';
              li.appendChild(el('q', { 'class': 'fitq-answer-text', text: a.text }));
              // saved from interview practice: the session's label goes blank once the session is deleted
              const from = a.from_label ? '; ' + a.from_label + (a.session_label ? ': ' + a.session_label : '') : '';
              li.appendChild(el('span', { 'class': 'muted', text: ' \u2014 ' + (a.role_label ? 'at ' + a.role_label : a.posting_label || 'not tied to one job') + from + '; answers: ' + (a.requirement || a.question) + ' (' + a.id + ', ' + (a.state || 'complete') + ', added ' + (a.added || '') + ')' }));
              const edit = button('Edit', { 'class': 'small link fitq-edit' }, function () { editor(); });
              const del = button('Delete', { 'class': 'small link del fitq-delete' }, function () {
                if (!window.confirm('Delete this answer from your profile? A bullet you made from it stays.')) return;
                action(del, { busy: 'Deleting…', host: msg, run: function (sig) { return api('POST', '/api/answers/' + enc(a.id) + '/delete', {}, sig); }, done: function () { JK.announce('Answer deleted.'); reload(true); } });
              });
              li.appendChild(el('span', { 'class': 'line-foot' }, [edit, del]));
              // an answer is evidence; it prints only as the bullet the person confirms from it
              if (a.bullet_id) li.appendChild(el('p', { 'class': 'muted fitq-became', text: 'Became a bullet: ' + a.bullet }));
              else li.appendChild(JK.makeBullet(a, (v.places || v.roles || []), function () { reload(true); }));
              li.appendChild(msg);
            }
            function editor() {
              li.textContent = '';
              const ta = el('textarea', { rows: '2', 'class': 'fitq-text', maxlength: String(v.max_text || 300), 'aria-label': 'Edit your answer' });
              ta.value = a.text;
              const sel = roleSelect(v.roles || [], a.role, 'Which job was this at?');
              const save = button('Save', { 'class': 'primary small fitq-edit-save' }, function () {
                action(save, { busy: 'Saving…', host: msg, timeout: 120000,
                  run: function (sig) { return api('PUT', '/api/answers/' + enc(a.id), { text: ta.value, role: sel.value, posting_id: id }, sig); },
                  done: function () { JK.announce('Answer updated.'); reload(true); } });
              });
              li.appendChild(ta); li.appendChild(sel);
              li.appendChild(el('p', { 'class': 'actions' }, [save, button('Cancel', { 'class': 'small' }, view)]));
              li.appendChild(msg);
            }
            view();
            return li;
          })));
        }
        declinedList(v);
      }
      /* A question like one you answered or declined before is not asked as new (core/similar.py, word overlap).
         The counts are shown, never silent; a match decides nothing: "Use that answer" links the earlier answer to
         this requirement (one answer, never a copy), "Answer anyway" asks it as usual. */
      function answeredBefore(v) {
        const sk = v.skipped || {};
        const said = [];
        if (sk.answered_before) said.push(sk.answered_before + (sk.answered_before === 1 ? ' question' : ' questions') + ' skipped: answered before');
        if (sk.declined_before) said.push(sk.declined_before + (sk.declined_before === 1 ? ' question' : ' questions') + ' skipped: declined before');
        if (said.length) box.appendChild(el('p', { 'class': 'muted', id: 'fitq-skipped', text: said.join('. ') + '.' }));
        const ab = v.answered_before || [];
        if (!ab.length) return;
        box.appendChild(el('h3', { text: 'Answered before (' + ab.length + ')' }));
        ab.forEach(function (x) {
          const msg = el('p', { 'class': 'inline-error', role: 'alert', hidden: 'hidden' });
          const kids = [el('p', {}, [el('b', { text: x.requirement }), el('span', { 'class': 'muted', text: x.hard ? '  (required)' : '  (nice to have)' })])];
          x.matches.forEach(function (m) {
            const use = button('Use that answer', { 'class': 'small primary fitq-use', 'data-answer': m.answer_id }, function () {
              action(use, { busy: 'Linking…', host: msg, run: function (sig) { return api('POST', base + '/use', { row_id: x.row_id, answer_id: m.answer_id }, sig); },
                done: function () { JK.announce('That answer now counts for this requirement too.'); reload(true); } });
            });
            kids.push(el('p', { 'class': 'fitq-like' }, [el('span', { text: 'You answered something similar for ' + m.label + ': ' }), el('q', { text: m.answer }), ' ', use]));
          });
          const anyway = button('Answer anyway', { 'class': 'small fitq-anyway' }, function () {
            action(anyway, { busy: 'Opening…', host: msg, run: function (sig) { return api('POST', base + '/anyway', { row_id: x.row_id }, sig); }, done: paint });
          });
          kids.push(el('p', { 'class': 'actions' }, [anyway]), msg);
          box.appendChild(el('div', { 'class': 'fitq fitq-before', 'data-row': x.row_id }, kids));
        });
      }
      function declinedList(v) {
        const d = v.declined || [];
        if (!d.length) return;
        box.appendChild(el('h3', { text: 'Declined (' + d.length + ')' }));
        box.appendChild(el('ul', { id: 'fitq-declined' }, d.map(function (x) {
          const msg = el('p', { 'class': 'inline-error', role: 'alert', hidden: 'hidden' });
          const undo = x.undo ? button('Undo', { 'class': 'small link fitq-undo' }, function () {
            action(undo, { busy: 'Reopening…', host: msg, run: function (sig) { return api('POST', base + '/undo', { row_id: x.row_id }, sig); },
              done: function (b) { JK.announce('Question reopened.'); paint(b); } });
          }) : null;
          // declined before elsewhere: not asked here; the undo, once, asks it here
          const note = x.similar ? ' \u2014 Declined on ' + x.declined_on : ' \u2014 ' + x.state;
          return el('li', { 'data-row': x.row_id }, [el('span', { text: x.requirement }), el('span', { 'class': 'muted', text: note }), undo, msg]);
        })));
      }
      function reload(draftToo) {
        if (draftToo && !dirty) return load();
        api('GET', base).then(function (r) { if (gone) return; if (r.ok) paint(r.body); else { box.textContent = ''; box.appendChild(JK.errorBox((r.body && r.body.error) || 'Could not load the questions.', function () { reload(false); })); } });
      }
      reload(false);
      return box;
    }

    function layoutRow() {
      const design = el('span', { text: 'Design' });
      api('POST', '/api/resume-preview', { design_only: true }).then(r => {
        design.textContent = r.ok ? 'Design: ' + r.body.name : 'Design unavailable';
      });
      const third = el('input', { type: 'checkbox', id: 'third-page' });
      third.checked = !!JK.store.get('jobkit-third-page', false);
      third.addEventListener('change', function () { JK.store.set('jobkit-third-page', third.checked); });
      return { node: el('div', { 'class': 'layout-row' }, [
          design, el('a', { href: '#/settings', text: 'Edit in Settings' }),
          el('label', { title: 'A resume is cut to two pages unless you allow a third' }, [third, ' Allow a third page (used the next time you tailor)'])]) };
    }
    function plural(n, one, many) { return n + ' ' + (n === 1 ? one : many); }
    /** Everything that is not on the page, said before export: nothing is dropped silently. */
    function offPage(rep) {
      rep = rep || {};
      const box = el('section', { id: 'off-page', 'class': 'panel' }, [el('h2', { text: 'Not on this resume' })]);
      const left = rep.left_out || [], strip = rep.stripped || [], om = rep.omitted || [], re = rep.reworded || [];
      if (!left.length && !strip.length && !om.length && !re.length) { box.appendChild(el('p', { 'class': 'muted', text: 'Nothing is left out, and every bullet is worded as in your profile.' })); return box; }
      if (left.length) {
        box.appendChild(el('h3', { text: 'Left out: ' + plural(left.length, 'entry', 'entries') + ' with no content' }));
        box.appendChild(el('ul', { id: 'left-out-entries' }, left.map(function (x) { return el('li', {}, [el('span', { text: x.label + ' ' }), el('a', { href: '#/profile/' + encodeURIComponent(x.id), 'class': 'buttonlike small', text: 'Add bullets' })]); })));
      }
      if (strip.length) {
        box.appendChild(el('h3', { text: 'Stripped: ' + plural(strip.length, 'line matches', 'lines match') + ' your \u201cnot true of me\u201d list' }));
        box.appendChild(el('ul', { id: 'stripped-lines' }, strip.map(function (x) { return el('li', {}, [el('q', { text: x.text }), el('span', { 'class': 'muted', text: ' matches \u201c' + x.phrase + '\u201d ' }), el('a', { href: '#/profile/' + encodeURIComponent(x.id), 'class': 'buttonlike small', text: 'Open it' })]); })));
      }
      if (om.length) {
        box.appendChild(el('details', { id: 'omitted-items' }, [el('summary', { text: 'Omitted: ' + plural(om.length, 'profile item is', 'profile items are') + ' not on this resume' }),
          el('ul', {}, om.map(function (x) { return el('li', {}, [el('b', { text: x.kind + ': ' }), el('span', { text: x.label }), el('span', { 'class': 'muted', text: ' \u2014 ' + x.reason + ' ' }), el('a', { href: '#/profile/' + encodeURIComponent(x.id), text: 'Open' })]); }))]));
      }
      if (re.length) {
        box.appendChild(el('details', { id: 'reworded-lines' }, [el('summary', { text: 'Reworded: ' + plural(re.length, 'bullet is', 'bullets are') + ' not word for word from your profile' }),
          el('ul', {}, re.map(function (x) { return el('li', {}, [el('q', { text: x.text }), x.original ? el('span', { 'class': 'muted', text: ' \u2014 in your profile (' + x.id + '): ' + x.original }) : el('span', { 'class': 'muted', text: ' \u2014 no single profile bullet matches' })]); }))]));
      }
      return box;
    }
    /** After an export: the page count against what was allowed, and anything the file leaves out. */
    function exportNotes(out, b) {
      const kids = [];
      if (b.pages) kids.push(el('p', { 'class': b.pages > (b.max_pages || 2) ? 'caution' : 'muted', id: 'export-pages',
        text: 'The PDF has ' + plural(b.pages, 'page', 'pages') + '; nothing is cut off.' + (b.pages > (b.max_pages || 2) ? ' That is more than the ' + (b.max_pages || 2) + ' allowed: delete a bullet above and export again, or tick Allow a third page and re-tailor.' : '') }));
      if (b.trimmed && b.trimmed.length) kids.push(el('details', {}, [
        el('summary', { text: plural(b.trimmed.length, 'line') + ' left out to fit the page limit' }),
        el('ul', {}, b.trimmed.map(x => el('li', { text: x.text + ' — ' + x.reason })))
      ]));
      if (b.layout_warning) kids.push(el('p', { 'class': 'caution', text: '\u26a0 ' + b.layout_warning }));
      if ((b.left_out || []).length) kids.push(el('p', { 'class': 'caution', id: 'export-left-out' }, [el('span', { text: 'Left out: ' + plural(b.left_out.length, 'entry', 'entries') + ' with no content. ' }),
        el('a', { href: '#/profile/' + encodeURIComponent(b.left_out[0].id), 'class': 'buttonlike small', text: 'Add bullets' })]));
      if (kids.length) out.appendChild(el('div', { 'class': 'panel', 'data-panel': 'export-notes' }, kids));
    }

    function showNoDraft() {
      setBadge('not tailored yet', 'muted');
      const out = exportBox();
      const err = el('p', { 'class': 'inline-error', role: 'alert', hidden: 'hidden' });
      const go = button('Tailor now', { id: 'tailor-now', 'class': 'primary' }, function () { runTailor(go, err); });
      const plain = button('Export my resume without tailoring', { id: 'export-plain' }, function () {
        action(plain, { busy: 'Exporting…', timeout: 120000, run: function (sig) { return api('POST', '/api/postings/' + enc(id) + '/export-untailored', {}, sig); },
          done: function (b) { JK.showExport(out, b); exportNotes(out, b); out.appendChild(JK.markAppliedBox(id, { resume: b.file, cover: '' })); } });
      });
      const lay = layoutRow();
      const prof = state.profile || {};
      const bare = (prof.roles || []).filter(function (r) { return !(r.bullets || []).some(function (b) { return String(b.text || '').trim(); }); })
        .map(function (r) { return { id: r.id, label: [r.title, r.company].filter(Boolean).join(' at ') || 'A role with no title' }; });
      body.textContent = '';
      body.appendChild(el('div', { 'class': 'panel', id: 'no-draft' }, [
        el('p', { text: 'This pick has no tailored draft yet.' + (providerOff() ? ' Tailoring needs a provider, and none is set.' : '') }),
        el('p', { 'class': 'actions' }, [go, providerOff() ? el('a', { href: '#/provider', 'class': 'buttonlike', text: 'Set a provider' }) : null, plain]), lay.node, err, out]));
      body.appendChild(fitQuestions(showDraft));
      if (bare.length || L.denied(prof).length) body.appendChild(offPage({ left_out: bare, stripped: L.denied(prof) }));
    }

    function showDraft(d) {
      setBadge('✓ tailored', 'ok');
      const labels = d.labels || {};
      const out = exportBox();
      const used = { resume: '', cover: '' };
      const saveNote = el('span', { id: 'draft-status', role: 'status', 'class': 'muted' });
      const areas = [];
      function line(text, label, rows) {
        const ta = el('textarea', { rows: String(rows || 1), 'class': 'line', 'aria-label': label });
        ta.value = text;
        ta.addEventListener('input', function () { dirty = true; saveNote.textContent = 'Not saved yet.'; grow(ta); });
        areas.push(ta);
        return ta;
      }
      const summary = line((d.summary && d.summary.text) || '', 'Summary', 1);
      const roleBoxes = (d.roles || []).map(function (r) {
        const ul = el('ul', { 'class': 'draft-bullets' });
        const rows = [];
        (r.bullets || []).forEach(function (b, i) {
          const ta = line(b.text, 'Bullet ' + (i + 1) + ' of ' + (labels[r.role_id] || r.role_id), 1);
          const row = { b: b, ta: ta };
          row.node = el('li', {}, [ta, el('div', { 'class': 'line-foot' }, [JK.tags(b.cites, labels),
            button('Delete', { 'class': 'small link del', 'aria-label': 'Delete this bullet' }, function () { rows.splice(rows.indexOf(row), 1); row.node.remove(); dirty = true; saveNote.textContent = 'Not saved yet.'; })])]);
          rows.push(row); ul.appendChild(row.node);
        });
        return { r: r, rows: rows, node: el('div', { 'class': 'draft-role', 'data-role': r.role_id }, [el('h3', { text: labels[r.role_id] || r.role_id }), ul]) };
      });
      const cover = (d.cover || []).map(function (c, i) {
        const ta = line(c.text, 'Cover note paragraph ' + (i + 1), 1);
        return { c: c, ta: ta, node: el('div', { 'class': 'cover-par' }, [ta, el('div', { 'class': 'line-foot' }, [JK.tags(c.cites, labels)])]) };
      });
      function collect() {
        const o = JSON.parse(JSON.stringify(d));
        delete o.labels; delete o.report; delete o.headlines;
        if (headSel) o.headline = { id: headSel.value };
        o.summary = { text: summary.value.trim(), cites: (d.summary && d.summary.cites) || [] };
        o.roles = roleBoxes.map(function (x) {
          return { role_id: x.r.role_id, bullets: x.rows.map(function (row) { return { text: row.ta.value.trim(), cites: row.b.cites, flagship: !!row.b.flagship }; }).filter(function (b) { return b.text; }) };
        });
        o.cover = cover.map(function (x) { return { text: x.ta.value.trim(), cites: x.c.cites, sentences: x.c.sentences }; }).filter(function (c) { return c.text; });
        return o;
      }
      const err = el('p', { 'class': 'inline-error', role: 'alert', hidden: 'hidden' });
      const lay = layoutRow();
      const heads = d.headlines || [];
      const headSel = heads.length ? el('select', { id: 'headline', 'aria-label': 'Headline under your name' }, heads.map(function (h) { return el('option', { value: h.id, text: h.text }); })) : null;
      if (headSel) { headSel.value = (d.headline && d.headline.id) || heads[0].id; headSel.addEventListener('change', function () { dirty = true; saveNote.textContent = 'Not saved yet.'; }); }
      function save(sig) {
        return api('PUT', '/api/drafts/' + enc(id), collect(), sig).then(function (r) {
          if (r.ok) { dirty = false; saveNote.textContent = 'Saved.'; }
          return r;
        });
      }
      const saveBtn = button('Save draft', { id: 'save-draft' }, function () { action(saveBtn, { busy: 'Saving…', host: err, run: save }); });
      function exporter(btn, path, kind) {
        return function () {
          action(btn, { busy: 'Exporting…', timeout: 120000, host: err,
            run: async function (sig) {
              if (dirty) { const s = await save(sig); if (!s.ok) return s; }
              return api('POST', '/api/drafts/' + enc(id) + path, {}, sig);
            },
            done: function (b) { used[kind] = b.file; JK.showExport(out, b); exportNotes(out, b); out.appendChild(JK.markAppliedBox(id, used)); } });
        };
      }
      const expResume = button('Export resume PDF', { id: 'export', 'class': 'primary' });
      expResume.addEventListener('click', exporter(expResume, '/export', 'resume'));
      const expCover = button('Export cover PDF', { id: 'export-cover', 'class': 'primary' });
      expCover.addEventListener('click', exporter(expCover, '/export-cover', 'cover'));
      const confirmBox = el('span', { id: 'retailor-confirm', hidden: 'hidden' });
      const reBtn = button('Re-tailor', { id: 'retailor' }, function () {
        confirmBox.hidden = false; confirmBox.textContent = '';
        const yes = button('Yes, replace this draft', { 'class': 'small', id: 'retailor-yes' }, function () { confirmBox.hidden = true; runTailor(reBtn, err); });
        confirmBox.appendChild(el('span', { text: ' Re-tailor writes a new draft and replaces this one, edits included. ' }));
        confirmBox.appendChild(yes);
        confirmBox.appendChild(button('Cancel', { 'class': 'small link' }, function () { confirmBox.hidden = true; reBtn.focus(); }));
        yes.focus();
      });
      const skipBtn = button('Skip this pick', { id: 'pick-skip' }, function () {
        action(skipBtn, { busy: 'Skipping…', host: err, run: function (sig) { return api('POST', '/api/picks/' + enc(id) + '/skip', {}, sig); },
          done: function (b) { const r = JK.rowById(id); if (r) r.state = b.state || 'skipped'; dirty = false; JK.paintShell(); JK.go('picks'); } });
      });
      const dropped = d.rejected || [];
      const left = el('section', { id: 'left-out', 'class': 'panel' }, [el('h2', { text: 'Dropped by the fact guard (' + dropped.length + ')' })]);
      if (dropped.length) {
        left.appendChild(el('p', { 'class': 'muted', text: 'These lines could not be traced to your profile, so they are not in the draft.' }));
        left.appendChild(el('ul', {}, dropped.map(function (x) { return el('li', {}, [el('q', { text: x.text }), el('span', { 'class': 'muted', text: ' — ' + x.reason })]); })));
      } else left.appendChild(el('p', { 'class': 'muted', text: 'Nothing was dropped: every line traces to your profile.' }));
      body.textContent = '';
      if (d.notice) body.appendChild(el('p', { 'class': 'caution', role: 'status', text: d.notice }));
      const fs = d.fill_stats || {};
      if (fs.measure === 'estimate' && fs.measure_note) body.appendChild(el('p', { id: 'fill-estimate', 'class': 'caution', role: 'status',
        text: 'Measured by estimate; the page may be under-filled. ' + (fs.measure_note === 'browser_failed'
          ? 'The browser could not print the page to measure it. Export checks the real page count.'
          : 'No Chrome or Edge was found to measure the page. Install one, or set CHROME_BIN to its path.') }));
      const added = (d.added || []).filter(function (x) { return x.kind === 'bullet'; }).length;
      if (added) body.appendChild(el('p', { id: 'draft-added', 'class': 'muted', role: 'status',
        text: plural(added, 'bullet was', 'bullets were') + ' added from your profile word for word, because the page had room. Delete any you do not want.' }));
      body.appendChild(el('div', { id: 'draft', 'class': 'draft-cols' }, [
        el('section', { 'class': 'panel draft-pane', 'aria-labelledby': 'h-resume' }, [el('h2', { id: 'h-resume', text: 'Resume' }),
          el('p', { 'class': 'muted hint', text: 'Click any line to edit it. A reworded line must stay true to the items it cites (the small tags).' }),
          headSel ? el('label', { 'class': 'field' }, [el('span', { text: 'Headline (one of yours, from Profile)' }), headSel]) : null,
          el('h3', { text: 'Summary' }), summary, el('div', { 'class': 'line-foot' }, [JK.tags(d.summary && d.summary.cites, labels)])
        ].concat(roleBoxes.map(function (x) { return x.node; }))),
        el('section', { 'class': 'panel draft-pane', 'aria-labelledby': 'h-cover' }, [el('h2', { id: 'h-cover', text: 'Cover note' })].concat(cover.length ? cover.map(function (x) { return x.node; }) : [el('p', { 'class': 'muted', text: 'The draft has no cover note.' })]))
      ]));
      body.appendChild(fitQuestions(showDraft));
      body.appendChild(left);
      body.appendChild(offPage(d.report));
      body.appendChild(lay.node);
      body.appendChild(el('p', { 'class': 'actions' }, [expResume, expCover, saveBtn, reBtn, skipBtn, saveNote]));
      body.appendChild(confirmBox);
      body.appendChild(err);
      body.appendChild(out);
      areas.forEach(grow);
    }

    async function load() {
      const u = state.ui[id];
      if (u && u.phase === 'tailoring') {
        setBadge('tailoring…', 'muted', true);
        body.textContent = '';
        body.appendChild(JK.skeleton(6, 'Tailoring this pick. This can take a minute…'));
        return;
      }
      const r = await api('GET', '/api/drafts/' + enc(id));
      if (gone) return;
      if (r.ok) return showDraft(r.body);
      if (/no draft/i.test((r.body && r.body.error) || '')) return showNoDraft();
      setBadge('', 'muted');
      body.textContent = '';
      body.appendChild(JK.errorBox(r.body.error || 'Could not load the draft.', load));
    }

    JK.show(
      el('p', { 'class': 'crumb' }, [el('a', { href: '#/picks', id: 'back', text: '← My picks' })]),
      el('div', { 'class': 'titleline' }, [head, badge]),
      body
    );
    const offs = [JK.on('list', paintHead), JK.on('row:' + id, function () { const u = state.ui[id]; if (!dirty && (!u || u.phase !== 'picking')) load(); })];
    JK.cleanup = function () { gone = true; offs.forEach(function (o) { o(); }); };
    paintHead();
    load();
  }

  JK.route('picks', picksScreen);
  JK.route('pick', pickScreen);
})();
