/* Interview prep (optional module, off by default): make a prep session for a tracked posting, list the saved
   sessions, read one, study one question per page (notes, concept drill-down, a diagram, stories from the
   knowledge base), and practise it (an answer, up to two follow-ups, feedback and a debrief). Speech goes only
   through web/speech.js: on-device recognition and local voices only, each off until turned on for the session;
   typed answers are the default and the server only ever gets text. Everything shown is set as text, never as markup: pasted text and provider replies are
   untrusted. Diagrams are drawn from the server's layout (numbers and plain text) with SVG elements and text
   nodes; nothing is fetched from anywhere else. */
(function () {
  'use strict';
  const JK = window.JK, el = JK.el, api = JK.api, show = JK.show, SP = window.JKSpeech;
  const speechPrefs = {};   // per prep session, in memory only: speech is opted into again after a reload

  const WITHHELD = 'Parts of this are hidden because they now match your "Not true of me" list.';
  function withheldNote(parts) {
    return el('p', { 'class': 'muted coach-withheld', role: 'note', text: WITHHELD + (parts && parts.length ? ' (' + parts.join(', ') + ')' : '') });
  }
  function hiddenQuestion() {
    return el('p', { 'class': 'muted coach-withheld', role: 'note', text: 'This question is hidden because it now matches your "Not true of me" list.' });
  }

  function offPanel(message) {
    show(
      el('h1', { 'data-screen': 'coach', text: 'Interview prep' }),
      el('p', { id: 'coach-off', role: 'status', text: message || 'The Interview prep module is off. Turn it on in Modules to use it.' }),
      el('p', {}, [el('button', { type: 'button', id: 'coach-modules', text: 'Open Modules', onclick: function () { JK.go('modules'); } })])
    );
  }

  function outline(d) {
    const names = {};
    d.nodes.forEach(function (n) { names[n.id] = n.label; });
    const lines = d.edges.length
      ? d.edges.map(function (e) { return names[e.from] + ' → ' + names[e.to] + (e.label ? ' (' + e.label + ')' : ''); })
      : d.nodes.map(function (n) { return n.label; });
    return el('ul', { 'class': 'coach-diagram' }, lines.map(function (t) { return el('li', { text: t }); }));
  }

  const SVG = 'http://www.w3.org/2000/svg';  // the namespace name, not a request: nothing is fetched
  function svg(tag, attrs, kids) {
    const n = document.createElementNS(SVG, tag);
    Object.keys(attrs || {}).forEach(function (k) { if (k === 'text') n.textContent = attrs[k]; else n.setAttribute(k, String(attrs[k])); });
    (kids || []).forEach(function (c) { if (c) n.appendChild(c); });
    return n;
  }
  // Draws a layout from /api/coach/sessions/<id>/questions/<q> as inline SVG. Labels are text nodes only.
  function drawDiagram(L, mid) {
    const kids = [svg('defs', {}, [svg('marker', { id: mid, viewBox: '0 0 10 10', refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: 'auto-start-reverse' },
      [svg('path', { d: 'M0,0 L10,5 L0,10 z', 'class': 'coach-svg-head' })])])];
    (L.lifelines || []).forEach(function (l) { kids.push(svg('line', { x1: l.x, y1: l.y1, x2: l.x, y2: l.y2, 'class': 'coach-svg-life' })); });
    L.boxes.forEach(function (b) {
      kids.push(svg('rect', { x: b.x, y: b.y, width: b.w, height: b.h, rx: 6, 'class': 'coach-svg-box' }));
      const t = svg('text', { x: b.x + b.w / 2, y: b.y + b.h / 2 - (b.lines.length - 1) * 8 + 5, 'text-anchor': 'middle', 'class': 'coach-svg-text' });
      b.lines.forEach(function (line, i) { t.appendChild(svg('tspan', { x: b.x + b.w / 2, dy: i ? 16 : 0, text: line })); });
      kids.push(t);
    });
    L.arrows.forEach(function (a) {
      kids.push(svg('line', { x1: a.x1, y1: a.y1, x2: a.x2, y2: a.y2, 'class': 'coach-svg-line', 'marker-end': 'url(#' + mid + ')' }));
      if (a.label) kids.push(svg('text', { x: a.lx, y: a.ly, 'text-anchor': 'middle', 'class': 'coach-svg-label', text: a.label }));
    });
    return svg('svg', { viewBox: '0 0 ' + L.width + ' ' + L.height, width: L.width, height: L.height, 'class': 'coach-svg',
      role: 'img', 'aria-label': 'Diagram (' + L.kind + ') with ' + L.boxes.length + ' parts; the outline below lists the same steps as text.' }, kids);
  }

  function sessionView(s) {
    const kids = [
      el('h1', { 'data-screen': 'coach-session', text: 'Prep: ' + (s.title || 'posting') + (s.company ? ' at ' + s.company : '') }),
      el('p', { 'class': 'muted', text: 'Made ' + (s.created_at || '') + '. ' + s.questions.length + ' likely questions. Open one to study it on its own page.' })
    ];
    if (s.withheld) kids.push(withheldNote());
    s.questions.forEach(function (q, i) {
      if (q.hidden) { kids.push(el('section', { 'class': 'card coach-question', 'data-question': q.id }, [el('h3', { text: (i + 1) + '. (hidden)' }), hiddenQuestion()])); return; }
      const box = [el('h3', { text: (i + 1) + '. ' + q.question })];
      if (q.withheld) box.push(withheldNote(q.withheld));
      if (q.why) box.push(el('p', { 'class': 'muted coach-why', text: 'Why it is likely: ' + q.why }));
      if (q.needs_example) box.push(el('p', {}, [el('span', { 'class': 'badge caution coach-gap', text: 'You need a real example here' })]));
      if (s.notes && s.notes[q.id]) box.push(el('p', { 'class': 'muted', text: 'You have notes on this one.' }));
      box.push(el('p', {}, [el('button', { type: 'button', 'class': 'coach-study', text: 'Study this question', onclick: function () { JK.go('coach', s.id + '/' + q.id); } }),
        ' ', el('button', { type: 'button', 'class': 'coach-practise', text: 'Practise it', onclick: function () { JK.go('coach', s.id + '/' + q.id + '/practice'); } })]));
      kids.push(el('section', { 'class': 'card coach-question', 'data-question': q.id }, box));
    });
    kids.push(el('p', {}, [el('button', { type: 'button', id: 'coach-back', text: 'Back to prep sessions', onclick: function () { JK.go('coach'); } })]));
    show.apply(null, kids);
  }

  function storyBlock(st, sid, qid) {
    const host = el('section', { 'class': 'card coach-stories', 'aria-labelledby': 'coach-stories-h' });
    const msg = el('p', { role: 'status', 'class': 'muted', id: 'coach-story-msg' });
    function paint(s) {
      host.replaceChildren(el('h2', { id: 'coach-stories-h', text: 'Your stories' }),
        el('p', { 'class': 'muted', text: 'Told only from your knowledge base. Each story cites the items it comes from and is checked against them and your "Not true of me" list every time it is shown.' }));
      s.stories.forEach(function (x) {
        host.appendChild(el('blockquote', { 'class': 'coach-story' }, [el('p', { text: x.text }),
          el('p', { 'class': 'muted coach-cites', text: 'From: ' }, [el('span', {}, x.items.map(function (it) { return el('span', { 'class': 'tag', title: it.label, text: it.id }); }))])]));
      });
      if (s.story_gap) {
        host.appendChild(el('p', {}, [el('span', { 'class': 'badge caution coach-gap', text: s.gap_text })]));
        if (s.story_tried) host.appendChild(el('p', { 'class': 'muted', text: s.story_set_aside.length
          ? 'Nothing in your knowledge base backs a story for this question yet (' + s.story_set_aside.join('; ') + '). Add the real example to your profile, then try again.'
          : 'Nothing in your knowledge base fits this question yet. Add the real example to your profile, then try again.' }));
      }
      const btn = el('button', { type: 'button', id: 'coach-story-make', text: s.story_tried ? 'Look again in my knowledge base' : 'Find a story in my knowledge base', onclick: async function () {
        btn.disabled = true;
        msg.textContent = 'Asking your provider to pick from your knowledge base. This can take a minute.';
        const r = await api('POST', '/api/coach/sessions/' + encodeURIComponent(sid) + '/questions/' + encodeURIComponent(qid) + '/story', {});
        btn.disabled = false;
        if (r.ok) { msg.textContent = ''; paint(r.body.study); return; }
        msg.textContent = (r.body && r.body.error) || 'Could not make a story.';
      } });
      host.appendChild(el('p', {}, [btn]));
      host.appendChild(msg);
    }
    paint(st);
    return host;
  }

  function conceptBlock(st, sid) {
    const q = st.question;
    if (!q.concepts || !q.concepts.length) return null;
    const host = el('section', { 'class': 'card coach-concepts-box' }, [el('h2', { text: 'Concepts' }),
      el('p', { 'class': 'muted', text: 'Ask for a simpler or a deeper explanation. It is made once by your provider and kept with this session.' })]);
    q.concepts.forEach(function (c) {
      const out = el('div', { 'class': 'coach-drill', 'aria-live': 'polite' });
      const msg = el('p', { role: 'status', 'class': 'muted' });
      function put(d) {
        out.replaceChildren(el('p', { 'class': 'label', text: (d.mode === 'simpler' ? 'Simpler' : 'Deeper') + ':' }), el('p', { text: d.text }));
      }
      ['simpler', 'deeper'].forEach(function (mode) {
        const have = st.drills[mode + ':' + c.toLowerCase()];
        if (have) out.appendChild(el('div', {}, [el('p', { 'class': 'label', text: (mode === 'simpler' ? 'Simpler' : 'Deeper') + ':' }), el('p', { text: have.text })]));
      });
      function ask(mode, label) {
        const b = el('button', { type: 'button', 'class': 'small coach-drill-' + mode, text: label, onclick: async function () {
          b.disabled = true;
          msg.textContent = 'Asking your provider…';
          const r = await api('POST', '/api/coach/sessions/' + encodeURIComponent(sid) + '/concepts', { concept: c, mode: mode });
          b.disabled = false;
          if (r.ok) { msg.textContent = r.body.drill.cached ? 'Saved earlier.' : ''; put(r.body.drill); return; }
          msg.textContent = (r.body && r.body.error) || 'Could not explain it.';
        } });
        return b;
      }
      host.appendChild(el('div', { 'class': 'coach-concept', 'data-concept': c }, [
        el('h3', { text: c }),
        el('p', {}, [ask('simpler', 'Explain it simpler'), ' ', ask('deeper', 'Go deeper')]), msg, out]));
    });
    return host;
  }

  function studyView(st) {
    const q = st.question, sid = st.session.id;
    const notes = JK.field('Your notes (kept only in this session, on this computer)', st.notes, true);
    notes.input.id = 'coach-notes-text';
    notes.input.rows = 6;
    const saved = el('span', { role: 'status', 'class': 'muted', id: 'coach-notes-msg' });
    const save = el('button', { type: 'button', id: 'coach-notes-save', text: 'Save notes', onclick: async function () {
      save.disabled = true;
      const r = await api('POST', '/api/coach/sessions/' + encodeURIComponent(sid) + '/questions/' + encodeURIComponent(q.id) + '/notes', { notes: notes.input.value });
      save.disabled = false;
      saved.textContent = r.ok ? 'Saved.' : ((r.body && r.body.error) || 'Could not save the notes.');
      if (r.ok) JK.dirty = null;
    } });
    notes.input.addEventListener('input', function () { saved.textContent = ''; JK.dirty = function () { return true; }; });
    const nav = el('p', { 'class': 'coach-nav' }, [
      el('button', { type: 'button', id: 'coach-prev', text: '← Previous', onclick: function () { if (st.prev) JK.go('coach', sid + '/' + st.prev); } }),
      ' ', el('span', { 'class': 'muted', text: 'Question ' + (st.index + 1) + ' of ' + st.count }), ' ',
      el('button', { type: 'button', id: 'coach-next', text: 'Next →', onclick: function () { if (st.next) JK.go('coach', sid + '/' + st.next); } }),
      ' ', el('button', { type: 'button', id: 'coach-up', text: 'All questions', onclick: function () { JK.go('coach', sid); } })
    ]);
    nav.querySelector('#coach-prev').disabled = !st.prev;
    nav.querySelector('#coach-next').disabled = !st.next;
    const kids = [
      el('p', { 'class': 'muted', text: 'Studying: ' + (st.session.title || 'posting') + (st.session.company ? ' at ' + st.session.company : '') }),
      el('h1', { 'data-screen': 'coach-study', text: q.hidden ? 'Question ' + (st.index + 1) + ' (hidden)' : q.question }), nav
    ];
    if (q.hidden) {
      kids.push(hiddenQuestion());
      show.apply(null, kids);
      JK.keys = {
        ArrowRight: function () { if (st.next) JK.go('coach', sid + '/' + st.next); },
        ArrowLeft: function () { if (st.prev) JK.go('coach', sid + '/' + st.prev); }
      };
      return;
    }
    if (q.withheld) kids.push(withheldNote(q.withheld));
    kids.push(el('p', {}, [el('button', { type: 'button', id: 'coach-practise', text: 'Practise this question', onclick: function () { JK.go('coach', sid + '/' + q.id + '/practice'); } })]));
    if (q.why) kids.push(el('p', { 'class': 'muted coach-why', text: 'Why it is likely: ' + q.why }));
    const ans = [el('h2', { text: 'Answer to study' })];
    if (q.answer) ans.push(el('p', { 'class': 'coach-answer', text: q.answer }));
    if (q.needs_example) ans.push(el('p', { 'class': 'muted', text: 'A strong answer here needs a real example from your own work: see Your stories below.' }));
    kids.push(el('section', { 'class': 'card' }, ans));
    if (st.layout && q.diagram) {
      kids.push(el('section', { 'class': 'card coach-figure' }, [el('h2', { text: 'Diagram' }),
        el('div', { 'class': 'coach-svg-wrap' }, [drawDiagram(st.layout, 'coach-arrow-' + q.id)]),
        el('p', { 'class': 'label', text: 'Outline' }), outline(q.diagram)]));
    }
    kids.push(conceptBlock(st, sid));
    kids.push(storyBlock(st, sid, q.id));
    kids.push(el('section', { 'class': 'card coach-notes' }, [el('h2', { text: 'Notes' }), notes.node, el('p', {}, [save, ' ', saved])]));
    show.apply(null, kids);
    JK.keys = {
      ArrowRight: function () { if (st.next) JK.go('coach', sid + '/' + st.next); },
      ArrowLeft: function () { if (st.prev) JK.go('coach', sid + '/' + st.prev); }
    };
  }

  function linkLine(link) {
    const bits = [];
    if (link && link.round) {
      const r = link.round;
      bits.push((r.this_session ? 'For the ' : 'Next recorded round: ') + (r.kind || 'interview') + ' round' +
        (r.scheduled_on ? ' on ' + r.scheduled_on + (r.scheduled_time ? ' at ' + r.scheduled_time : '') : ', date not set') +
        (r.days_until === 0 ? ' (today)' : r.days_until ? ' (in ' + r.days_until + (r.days_until === 1 ? ' day)' : ' days)') : '') +
        (r.outcome && r.outcome !== 'pending' ? ', ' + r.outcome : ''));
    } else {
      bits.push('No interview round recorded for this posting yet.');
    }
    if (link && link.status) bits.push('Application: ' + link.status + '.');
    return el('p', { 'class': 'muted coach-link', text: bits.join(' ') });
  }

  /* "Save to my knowledge base", next to one of the person's own practice answers or their debrief note, and only
     on the click: the server reads the words from the session (never from the page), runs the "Not true of me" list,
     offers a similar answer already saved ("Link to that one" or "Save as new"), then the shape check with its one
     follow-up (core/coach_kb.py). The coach's own answer, feedback and questions have no such button. */
  function kbBox(pg, src, key) {
    const kb = pg.kb;
    const url = '/api/coach/sessions/' + encodeURIComponent(pg.session.id) + '/kb';
    const box = el('div', { 'class': 'coach-kb', 'data-key': key });
    const msg = el('p', { 'class': 'inline-error', role: 'alert', hidden: 'hidden' });
    const places = kb.places || [];
    let where = '';
    function btn(text, cls, fn) { return el('button', { type: 'button', 'class': 'small ' + cls, text: text, onclick: fn }); }
    async function post(b, body, then) {
      b.disabled = true; msg.hidden = true;
      const r = await api('POST', url, Object.assign({}, src, { target: where, target_confirmed: !!where }, body));
      b.disabled = false;
      if (!r.ok) { msg.textContent = (r.body && r.body.error) || 'Could not save to your knowledge base.'; msg.hidden = false; return; }
      then(r.body);
    }
    function reply(v) {
      if (v.saved) return saved(v.saved, false, v.places || places);
      if (v.linked) return saved({ id: v.linked }, true);
      if (v.similar) return similarStep(v.similar);
      if (v.follow_up) return followUp(v.follow_up);
      first('Nothing was saved.');
    }
    function saved(a, linked, pl) {
      box.replaceChildren(el('p', { 'class': 'muted coach-kb-done', role: 'status', text: linked
        ? 'Linked to your answer ' + a.id + ' in your knowledge base. No second copy was saved.'
        : 'In your knowledge base as ' + a.id + '. It counts toward your fit on every posting and prints only as a bullet you confirm.' }));
      if (!linked && a.text && (a.role || a.project)) box.appendChild(JK.makeBullet(a, pl || places, function () { JK.announce('Bullet added to your profile.'); }));
      else if (!linked) box.appendChild(el('p', { 'class': 'muted' }, [el('a', { href: '#/profile/answers-waiting', text: 'Make it a bullet or a project on Profile' })]));
    }
    function first(note) {
      const sel = el('select', { 'class': 'coach-kb-where', 'aria-label': 'Which job or project was this at?' },
        [el('option', { value: '', text: 'Where was this? (choose a job or project, or leave it)' })].concat(places.map(function (p) { return el('option', { value: p.id, text: p.label }); })));
      sel.value = where;
      sel.addEventListener('change', function () { where = sel.value; });
      const save = btn('Save to my knowledge base', 'coach-kb-save', function () { post(save, { action: 'save' }, reply); });
      box.replaceChildren.apply(box, [note ? el('p', { 'class': 'muted', role: 'status', text: note }) : null, sel, save, msg].filter(Boolean));
    }
    function similarStep(list) {
      const kids = [el('p', { 'class': 'muted', text: 'Your knowledge base already has something similar:' })];
      list.forEach(function (m) {
        const link = btn('Link to that one', 'coach-kb-link', function () { post(link, { action: 'link', answer_id: m.answer_id }, reply); });
        kids.push(el('p', { 'class': 'coach-kb-like', 'data-answer': m.answer_id }, [el('q', { text: m.answer }), el('span', { 'class': 'muted', text: ' (' + m.answer_id + (m.label ? ', ' + m.label : '') + ') ' }), link]));
      });
      const fresh = btn('Save as new', 'coach-kb-new', function () { post(fresh, { action: 'new' }, reply); });
      kids.push(el('p', { 'class': 'actions' }, [fresh]), msg);
      box.replaceChildren.apply(box, kids);
    }
    function followUp(f) {
      const ex = kb.exits || { never: 'I have never done that', enough: "That's all I have" };
      const ta = el('textarea', { rows: '2', 'class': 'coach-kb-more', 'aria-label': 'Add to your answer' });
      const add = btn('Add to my answer', 'primary coach-kb-add', function () { post(add, { action: 'save', text: ta.value }, reply); });
      const enough = btn(ex.enough, 'coach-kb-enough', function () { post(enough, { action: 'enough' }, reply); });
      const never = btn(ex.never, 'coach-kb-never', function () { post(never, { action: 'never' }, reply); });
      box.replaceChildren(el('p', {}, [el('span', { 'class': 'muted', text: 'You said: ' }), el('q', { text: f.so_far })]),
        el('p', { 'class': 'coach-kb-follow-up', text: f.follow_up_question }), el('p', { 'class': 'muted', text: f.reason }),
        ta, el('p', { 'class': 'actions' }, [add, enough, never]), msg);
    }
    const had = (kb.items || {})[key];
    if (had) saved({ id: had.answer_id }, !!had.linked);
    else if ((kb.pending || {})[key]) followUp(kb.pending[key]);
    else first('');
    return box;
  }

  function runSummary(run, pg) {
    const kids = [];
    run.turns.forEach(function (t, i) {
      kids.push(el('p', { 'class': 'label', text: t.kind === 'followup' ? 'Follow-up' : 'Question' }));
      kids.push(t.hidden ? el('p', { 'class': 'muted coach-withheld', text: '(hidden: it now matches your "Not true of me" list)' }) : el('p', { text: t.ask }));
      if (t.answer) kids.push(el('blockquote', { 'class': 'coach-said' }, [el('p', { text: t.answer }), t.spoken ? el('p', { 'class': 'muted', text: '(spoken)' }) : null]));
      else if (t.skipped) kids.push(el('p', { 'class': 'muted', text: '(skipped)' }));
      // your own words, so they can be kept: the coach's question above them cannot
      if (t.answer && pg && pg.kb) kids.push(kbBox(pg, { kind: 'practice', run_id: run.id, turn: i }, 'practice:' + pg.session.id + ':' + run.id + ':' + i));
    });
    if (run.status === 'done') {
      if (run.withheld) kids.push(withheldNote());
      if (run.feedback) kids.push(el('h3', { text: 'Feedback' }), el('p', { 'class': 'coach-feedback', text: run.feedback }));
      if (run.debrief) kids.push(el('h3', { text: 'Debrief' }), el('p', { 'class': 'coach-debrief', text: run.debrief }));
      if (run.concepts && run.concepts.length) {
        kids.push(el('h3', { text: 'Concepts' }), el('ul', {}, run.concepts.map(function (c) {
          return el('li', {}, [el('span', { 'class': 'badge ' + (c.rating === 'weak' ? 'caution' : 'ok'), text: c.rating === 'weak' ? 'Weak' : 'Fine' }),
            ' ' + c.concept + (c.note ? ': ' + c.note : '')]);
        })));
      }
    }
    return kids;
  }

  function practiceView(pg) {
    const q = pg.question, sid = pg.session.id;
    const base = '/api/coach/sessions/' + encodeURIComponent(sid) + '/practice';
    const head = [
      el('p', { 'class': 'muted', text: 'Practising: ' + (pg.session.title || 'posting') + (pg.session.company ? ' at ' + pg.session.company : '') }),
      el('h1', { 'data-screen': 'coach-practice', text: q.hidden ? 'Question ' + (pg.index + 1) + ' (hidden)' : q.question }),
      linkLine(pg.link),
      el('p', { 'class': 'coach-nav' }, [
        el('button', { type: 'button', id: 'coach-study-back', text: 'Study this question', onclick: function () { JK.go('coach', sid + '/' + q.id); } }), ' ',
        el('button', { type: 'button', id: 'coach-up', text: 'All questions', onclick: function () { JK.go('coach', sid); } })])
    ];
    if (q.hidden) return show.apply(null, head.concat([hiddenQuestion()]));
    const prefs = speechPrefs[sid] || (speechPrefs[sid] = SP.defaultPrefs());
    const lang = (document.documentElement.lang || navigator.language || 'en-US');
    let recognizer = null, listening = false, usedVoice = false, run = null;
    JK.cleanup = function () { SP.stopSpeaking(window); if (recognizer) { try { recognizer.abort(); } catch (e) { /* gone */ } } };

    // speech options: both off by default, per prep session
    const voice = SP.voiceSupport(window, lang);
    const speakBox = el('input', { type: 'checkbox', id: 'coach-speak' });
    speakBox.checked = prefs.speak && voice.ok;
    speakBox.disabled = !voice.ok;
    speakBox.addEventListener('change', function () { prefs.speak = speakBox.checked; if (!speakBox.checked) SP.stopSpeaking(window); });
    const listenBox = el('input', { type: 'checkbox', id: 'coach-listen', disabled: 'disabled' });
    const listenWhy = el('p', { 'class': 'muted', id: 'coach-listen-why', role: 'status', text: 'Checking whether this browser can recognise speech on this computer…' });
    const speechCard = el('section', { 'class': 'card coach-speech' }, [
      el('h2', { text: 'Voice (optional)' }),
      el('p', { 'class': 'muted', text: 'Typing is the default. Voice is used only on this computer: no audio is sent anywhere, and the server only ever gets your words as text. Each choice stays off until you turn it on for this prep session.' }),
      el('label', { 'class': 'check' }, [speakBox, ' Read the questions aloud (this computer\'s own voice)']),
      voice.ok ? null : el('p', { 'class': 'muted', id: 'coach-speak-why', text: voice.reason }),
      el('label', { 'class': 'check' }, [listenBox, ' Answer by voice (on-device recognition only)']),
      listenWhy
    ]);
    let listenSupport = null;
    SP.listenSupport(window, lang).then(function (s) {
      listenSupport = s;
      listenBox.disabled = !s.ok;
      listenBox.checked = s.ok && prefs.listen;
      listenWhy.textContent = s.ok ? 'Your browser recognises speech on this computer. You can still edit the words before sending.' : s.reason;
      paintMic();
    });
    listenBox.addEventListener('change', function () { prefs.listen = listenBox.checked; if (!listenBox.checked) stopListening(); paintMic(); });

    // the exchange
    const askLabel = el('p', { 'class': 'label', text: 'Question' });
    const askText = el('p', { 'class': 'coach-ask', 'aria-live': 'polite' });
    const box = JK.field('Your answer', '', true);
    box.input.id = 'coach-answer';
    box.input.rows = 7;
    box.input.addEventListener('input', function () { JK.dirty = function () { return !!box.input.value.trim(); }; });
    const msg = el('p', { role: 'status', 'class': 'muted', id: 'coach-practice-msg' });
    const mic = el('button', { type: 'button', id: 'coach-mic', hidden: 'hidden', onclick: function () { if (listening) stopListening(); else startListening(); } });
    const send = el('button', { type: 'button', id: 'coach-send', text: 'Send answer' });
    const finish = el('button', { type: 'button', id: 'coach-finish', text: 'Finish and get feedback' });
    const start = el('button', { type: 'button', id: 'coach-start', text: 'Start practice' });
    const exchange = el('section', { 'class': 'card coach-exchange', hidden: 'hidden' }, [askLabel, askText, box.node, el('p', {}, [mic, ' ', send, ' ', finish]), msg]);
    const result = el('section', { 'class': 'card coach-result', hidden: 'hidden' });
    const earlier = el('section', { 'class': 'coach-runs' });

    function paintMic() {
      const can = !!(listenSupport && listenSupport.ok && prefs.listen && run && run.can_answer);
      mic.hidden = !can;
      mic.textContent = listening ? 'Stop listening' : 'Speak your answer';
    }
    function startListening() {
      recognizer = SP.makeRecognizer(window, lang, listenSupport);
      if (!recognizer) { msg.textContent = 'Voice answers are not available on this computer, so type your answer.'; return; }
      const before = box.input.value.trim();
      recognizer.onresult = function (ev) {
        const t = SP.transcript(ev);
        box.input.value = [before, t.final, t.interim].filter(Boolean).join(' ');
        usedVoice = true;
        JK.dirty = function () { return !!box.input.value.trim(); };
      };
      recognizer.onerror = function (ev) {
        // never fall back to a network recognizer: say so and stay typed
        msg.textContent = 'Voice stopped (' + ((ev && ev.error) || 'error') + '). You can keep typing.';
      };
      recognizer.onend = function () { listening = false; recognizer = null; paintMic(); };
      try { recognizer.start(); listening = true; msg.textContent = 'Listening on this computer…'; } catch (e) { recognizer = null; msg.textContent = 'Voice could not start. You can type your answer.'; }
      paintMic();
    }
    function stopListening() {
      if (recognizer) { try { recognizer.stop(); } catch (e) { /* already stopped */ } }
      listening = false;
      paintMic();
    }
    function say(text) { if (prefs.speak && speakBox.checked) SP.speak(window, text, lang); }

    function paintRun(r, fresh) {
      run = r;
      const last = r.turns[r.turns.length - 1];
      if (r.status === 'done') {
        exchange.hidden = true;
        result.hidden = false;
        result.replaceChildren.apply(result, [el('h2', { text: 'How it went' })].concat(runSummary(r, pg)));
        start.textContent = 'Practise again';
        start.hidden = false;
        JK.dirty = null;
        return;
      }
      exchange.hidden = false;
      result.hidden = true;
      start.hidden = true;
      askLabel.textContent = last.kind === 'followup' ? 'Follow-up (' + (pg.max_followups - r.followups_left) + ' of ' + pg.max_followups + ')' : 'Question';
      askText.textContent = r.can_answer ? last.ask : 'No more follow-ups. Finish to get feedback.';
      box.input.disabled = !r.can_answer;
      send.disabled = !r.can_answer;
      finish.disabled = !r.can_finish;
      if (fresh && r.can_answer) { box.input.value = ''; usedVoice = false; say(last.ask); box.input.focus(); }
      paintMic();
    }

    start.onclick = async function () {
      start.disabled = true;
      const r = await api('POST', base, { qid: q.id });
      start.disabled = false;
      if (!r.ok) { msg.textContent = (r.body && r.body.error) || 'Could not start.'; return; }
      result.hidden = true;
      paintRun(r.body.run, true);
    };
    send.onclick = async function () {
      if (!box.input.value.trim()) { msg.textContent = 'Type or say an answer first, or press Finish.'; return; }
      stopListening();
      send.disabled = true; finish.disabled = true;
      msg.textContent = 'Sending your answer to your provider for a follow-up…';
      const r = await api('POST', base + '/' + encodeURIComponent(run.id) + '/answer', { answer: box.input.value, spoken: usedVoice });
      if (!r.ok) { msg.textContent = (r.body && r.body.error) || 'Could not send the answer.'; send.disabled = false; finish.disabled = !run.can_finish; return; }
      msg.textContent = '';
      JK.dirty = null;
      paintRun(r.body.run, true);
    };
    finish.onclick = async function () {
      if (box.input.value.trim() && run.can_answer && !window.confirm('Your last answer is not sent. Finish without it?')) return;
      stopListening();
      SP.stopSpeaking(window);
      send.disabled = true; finish.disabled = true;
      msg.textContent = 'Asking your provider for feedback against your notes. This can take a minute.';
      const r = await api('POST', base + '/' + encodeURIComponent(run.id) + '/finish', {});
      if (!r.ok) { msg.textContent = (r.body && r.body.error) || 'Could not get feedback.'; paintRun(run, false); return; }
      msg.textContent = '';
      paintRun(r.body.run, false);
    };

    const intro = el('p', { 'class': 'muted', text: 'Answer as you would in the room. Your provider may ask up to ' + pg.max_followups +
      ' follow-ups about what you said, then gives feedback against the answer to study' + (pg.has_notes ? ' and your notes' : '') +
      '. Your answers' + (pg.has_notes ? ' and notes' : '') + ' go to the provider you set, and are kept in this session on this computer.' });
    const kids = head.concat([intro, speechCard]);
    if (q.withheld) kids.push(withheldNote(q.withheld));
    if (pg.weak.length) {
      kids.push(el('p', { 'class': 'muted coach-weak-here', text: 'Weak before: ' + pg.weak.map(function (w) { return w.concept; }).join(', ') + '.' }));
    }
    kids.push(el('p', {}, [start]), exchange, result, earlier);
    const deb = pg.kb && pg.kb.debrief;
    if (deb) {   // the person's own debrief note for the session's interview round, which can be kept too
      kids.push(el('section', { 'class': 'card coach-debrief-note' }, [el('h2', { text: 'Your debrief note' }),
        el('p', { 'class': 'muted', text: 'For ' + deb.label + '.' }), el('blockquote', { 'class': 'coach-said' }, [el('p', { text: deb.text })]),
        kbBox(pg, { kind: 'debrief', qid: q.id }, deb.key)]));
    }
    show.apply(null, kids);
    const open = pg.runs.find(function (x) { return x.status === 'open'; });
    const done = pg.runs.filter(function (x) { return x.status === 'done'; });
    if (open) paintRun(open, false);
    if (done.length) {
      earlier.replaceChildren(el('h2', { text: 'Earlier practice' }));
      done.forEach(function (x) {
        earlier.appendChild(el('details', { 'class': 'card coach-run' }, [el('summary', { text: 'Practised ' + (x.finished_at || x.started_at || '') }), el('div', {}, runSummary(x, pg))]));
      });
    }
  }

  async function coachScreen(arg) {
    if (arg && /^[^/]+\/[^/]+\/practice$/.test(arg)) {
      const ids = arg.split('/');
      const r = await api('GET', '/api/coach/sessions/' + encodeURIComponent(ids[0]) + '/practice/' + encodeURIComponent(ids[1]));
      if (r.body && r.body.enabled === false) return offPanel(r.body.error);
      if (!r.ok) return show(el('h1', { text: 'Interview prep' }), JK.errorBox(r.body.error || 'Could not load that question.', function () { coachScreen(arg); }));
      return practiceView(r.body.practice);
    }
    if (arg && arg.indexOf('/') > 0) {
      const ids = arg.split('/');
      const r = await api('GET', '/api/coach/sessions/' + encodeURIComponent(ids[0]) + '/questions/' + encodeURIComponent(ids[1]));
      if (r.body && r.body.enabled === false) return offPanel(r.body.error);
      if (!r.ok) return show(el('h1', { text: 'Interview prep' }), JK.errorBox(r.body.error || 'Could not load that question.', function () { coachScreen(arg); }));
      return studyView(r.body.study);
    }
    if (arg) {
      const r = await api('GET', '/api/coach/sessions/' + encodeURIComponent(arg));
      if (r.body && r.body.enabled === false) return offPanel(r.body.error);
      if (!r.ok) return show(el('h1', { text: 'Interview prep' }), JK.errorBox(r.body.error || 'Could not load that session.', function () { coachScreen(arg); }));
      return sessionView(r.body.session);
    }
    const r = await api('GET', '/api/coach/sessions');
    if (r.body && r.body.enabled === false) return offPanel(r.body.error);
    const msg = el('p', { id: 'coach-msg', role: 'status', 'class': 'muted' });
    const list = el('div', { id: 'coach-sessions' });
    const weakBox = el('div', { id: 'coach-weak' });
    const pick = el('select', { id: 'coach-posting' });
    const round = el('select', { id: 'coach-round' });
    const email = JK.field('Recruiter email (paste it; optional)', '', true);
    const notes = JK.field('Format notes (who, how long, what kind of round; optional)', '', true);
    email.input.id = 'coach-email';
    email.input.rows = 8;
    notes.input.id = 'coach-notes';
    let rounds = [];
    function fillRounds() {
      round.replaceChildren(el('option', { value: '', text: 'No particular round' }));
      rounds.filter(function (x) { return x.posting_id === pick.value; }).forEach(function (x) {
        round.appendChild(el('option', { value: x.id, text: x.kind + ', ' + (x.scheduled_on || 'no date') + (x.with ? ', with ' + x.with : '') }));
      });
    }
    pick.addEventListener('change', fillRounds);
    function renderList(sessions) {
      list.replaceChildren();
      if (!sessions.length) { list.appendChild(el('p', { id: 'coach-empty', text: 'No prep sessions yet.' })); return; }
      sessions.forEach(function (s) {
        list.appendChild(el('section', { 'class': 'card coach-card', 'data-session': s.id }, [
          el('h3', { text: (s.title || 'Posting') + (s.company ? ' at ' + s.company : '') }),
          el('p', { 'class': 'muted', text: s.questions + ' questions, made ' + (s.created_at || '') }),
          el('p', {}, [
            el('button', { type: 'button', 'class': 'coach-open', text: 'Open', onclick: function () { JK.go('coach', s.id); } }),
            el('button', { type: 'button', 'class': 'coach-delete', text: 'Delete', onclick: async function () {
              const d = await api('POST', '/api/coach/sessions/' + encodeURIComponent(s.id) + '/delete', {});
              msg.textContent = d.ok ? 'Deleted.' : (d.body.error || 'Could not delete it.');
              coachScreen();
            } })
          ])
        ]));
      });
    }
    const make = el('button', { type: 'button', id: 'coach-make', text: 'Make prep session', onclick: async function () {
      if (!pick.value) { msg.textContent = 'Choose a posting first.'; return; }
      make.disabled = true;
      msg.textContent = 'Asking your provider for likely questions. This can take a minute or two.';
      const m = await api('POST', '/api/postings/' + encodeURIComponent(pick.value) + '/coach-sessions',
        { recruiter_email: email.input.value, format_notes: notes.input.value, round_id: round.value });
      make.disabled = false;
      if (m.ok) { JK.go('coach', m.body.session.id); return; }
      msg.textContent = m.body.error || 'Could not make the session.';
    } });
    show(
      el('h1', { 'data-screen': 'coach', text: 'Interview prep' }),
      el('p', { text: 'Make a prep session for one interview. Your provider proposes likely questions from the posting, the rounds you recorded and what you paste here; each comes with an answer to study, why it is likely and the concepts it needs. Pasted text is treated as data, never as instructions.' }),
      el('h2', { text: 'New prep session' }),
      el('label', { 'class': 'field' }, [el('span', { text: 'Posting' }), pick]),
      el('label', { 'class': 'field' }, [el('span', { text: 'Interview round' }), round]),
      email.node, notes.node,
      el('p', {}, [make]), msg,
      el('h2', { text: 'Saved sessions' }), list, weakBox
    );
    renderList(r.ok ? r.body.sessions : []);
    api('GET', '/api/coach/weak').then(function (w) {
      if (!w.ok || !w.body.weak.length) return;
      weakBox.replaceChildren(el('h2', { text: 'Concepts to work on' }),
        el('p', { 'class': 'muted', text: 'Rated weak in practice, across all your prep sessions. The ones still weak the last time come first.' }),
        el('ul', {}, w.body.weak.map(function (x) {
          return el('li', { text: x.concept + ': weak ' + x.weak + (x.weak === 1 ? ' time' : ' times') + (x.ok ? ', fine ' + x.ok : '') +
            (x.last_rating === 'weak' ? ' (still weak)' : ' (fine last time)') });
        })));
    });
    if (!r.ok) msg.textContent = r.body.error || 'Could not load the sessions.';
    const [apps, ivs] = await Promise.all([api('GET', '/api/applications'), api('GET', '/api/interviews')]);
    rounds = ivs.ok ? ivs.body.interviews : [];
    pick.replaceChildren(el('option', { value: '', text: 'Choose a posting you track' }));
    (apps.ok ? apps.body.applications : []).forEach(function (a) {
      pick.appendChild(el('option', { value: a.posting_id, text: a.title + (a.company ? ' at ' + a.company : '') }));
    });
    fillRounds();
  }

  JK.route('coach', coachScreen);
  JK.coachScreen = coachScreen;
})();
