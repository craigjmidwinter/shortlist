/* Profile manager: the saved profile as editable sections. Roles show their dates and bullets; bullets can be
   dragged (or moved with the buttons) to reorder them or to put them under another role. Lines the resume reader
   could not place wait here until each is placed or dismissed. Re-reading a resume is a reviewed merge.
   Everything is saved with the existing PUT /api/profile, and only when Save is pressed. */
(function () {
  'use strict';
  const JK = window.JK, L = JK.lib, el = JK.el, api = JK.api, button = JK.button, action = JK.action, store = JK.store;
  const state = JK.state;
  const SECTIONS = [['contact', 'Contact'], ['summary', 'Summary'], ['roles', 'Roles'], ['skills', 'Skills'], ['education', 'Education'],
                    ['projects', 'Projects'], ['stories', 'Stories'], ['answers', 'Answers'], ['deny', 'Not true of me'], ['prefs', 'Search preferences']];

  function dates(r) { return (r.start || 'no start date') + ' to ' + (r.end || 'present'); }
  function grow(ta) { ta.style.height = 'auto'; ta.style.height = (ta.scrollHeight + 2) + 'px'; }

  const WAITING = 'answers-waiting', WAITING_HREF = '#/profile/' + WAITING;   // the notice's link: #/profile/answers-waiting
  function profileScreen(target) {
    let p = L.clone(state.profile);
    let dirty = false, gone = false, cites = null, drag = null;
    let stored = JK.unplaced();
    let lost = stored.map(function (u) { return { section: u.section, text: u.text }; });
    const editing = {}, titles = {};
    JK.dirty = function () { return dirty; };
    JK.cleanup = function () { gone = true; };

    JK.main.className = 'has-savebar';
    const root = el('div', { id: 'profile-body' });
    const mergeBox = el('div', { id: 'merge-box' });
    const saveNote = el('span', { id: 'profile-status', role: 'status', 'class': 'muted' });
    const saveErrors = el('div', { id: 'profile-errors', role: 'alert' });
    function touch() { dirty = true; saveNote.textContent = 'Changes not saved yet.'; saveBtn.disabled = false; discardBtn.disabled = false; }
    function redraw(focusKey) {
      const top = JK.main.scrollTop;
      root.textContent = '';
      build();
      JK.main.scrollTop = top;
      if (focusKey) { const n = root.querySelector('[data-fk="' + focusKey + '"]'); if (n) n.focus({ preventScroll: false }); }
      paintCites();
    }

    // -- small bound fields --
    function bound(obj, key, attrs, multiline) {
      const input = multiline ? el('textarea', Object.assign({ rows: String(multiline) }, attrs || {})) : el('input', Object.assign({ type: 'text' }, attrs || {}));
      input.value = obj[key] === null || obj[key] === undefined ? '' : String(obj[key]);
      input.addEventListener('input', function () { obj[key] = input.value; touch(); if (multiline) grow(input); });
      return input;
    }
    function f(label, obj, key, attrs, multiline) { return el('label', { 'class': 'field' }, [el('span', { text: label }), bound(obj, key, attrs, multiline)]); }
    function listField(label, obj, key, hint) {
      const input = el('input', { type: 'text' });
      input.value = (obj[key] || []).join(', ');
      input.addEventListener('input', function () { obj[key] = L.splitList(input.value); touch(); });
      return el('label', { 'class': 'field' }, [el('span', { text: label }), input, hint ? el('small', { 'class': 'muted', text: hint }) : null]);
    }
    function section(id, title, kids, headExtra) {
      return el('section', { 'class': 'psec', id: 'sec-' + id, 'aria-labelledby': 'h-' + id }, [
        el('div', { 'class': 'sec-head' }, [el('h2', { id: 'h-' + id, tabindex: '-1', text: title }), headExtra || null])].concat(kids));
    }

    // -- which drafts cite an item --
    function citedIn(ids) {
      const out = [];
      if (!cites) return out;
      ids.forEach(function (id) { (cites[id] || []).forEach(function (pid) { if (out.indexOf(pid) < 0) out.push(pid); }); });
      return out;
    }
    function draftNames(pids) { return pids.map(function (pid) { return titles[pid] || pid; }).join('; '); }
    function citeSpan(ids) { return el('span', { 'class': 'cited', 'data-cites': ids.join(' ') }); }
    function paintCites() {
      Array.prototype.forEach.call(root.querySelectorAll('[data-cites]'), function (n) {
        const pids = citedIn(n.getAttribute('data-cites').split(' '));
        n.textContent = pids.length ? 'cited by ' + pids.length + (pids.length === 1 ? ' draft' : ' drafts') : '';
        n.title = pids.length ? draftNames(pids) : '';
      });
    }
    async function loadCites() {
      await (state.list.loaded ? Promise.resolve() : JK.loadList());
      const picked = state.list.rows.filter(function (r) { return r.state === 'picked'; });
      const drafts = [];
      for (const r of picked) {
        titles[r.posting_id] = [r.company, r.title].filter(Boolean).join(' · ');
        const d = await api('GET', '/api/drafts/' + encodeURIComponent(r.posting_id));
        if (gone) return;
        if (d.ok) drafts.push(Object.assign({}, d.body, { posting_id: r.posting_id }));
      }
      cites = L.citedBy(drafts);
      paintCites();
    }
    /** Delete at once when no draft cites the item; else ask first, naming the drafts. */
    function deleteButton(what, ids, host, doDelete, fk) {
      const btn = button('Delete', { 'class': 'small link del', 'aria-label': 'Delete ' + what }, function () {
        const pids = citedIn(ids);
        if (!pids.length) { doDelete(); return; }
        host.textContent = '';
        host.hidden = false;
        host.appendChild(el('span', { text: 'Cited by ' + pids.length + (pids.length === 1 ? ' draft' : ' drafts') + ' (' + draftNames(pids) + '). The draft keeps its wording but can no longer trace it. ' }));
        const yes = button('Delete anyway', { 'class': 'small' }, doDelete);
        host.appendChild(yes);
        host.appendChild(button('Keep', { 'class': 'small link' }, function () { host.hidden = true; btn.focus(); }));
        yes.focus();
      });
      if (fk) btn.setAttribute('data-fk', fk);
      return btn;
    }

    // -- roles and bullets --
    function bulletNode(role, b, i) {
      const ta = bound(b, 'text', { 'class': 'line', 'aria-label': 'Bullet ' + (i + 1) + ' of ' + (role.title || 'role'), 'data-fk': 'bullet:' + b.id }, 1);
      const flag = el('input', { type: 'checkbox' });
      flag.checked = b.flagship === true;
      flag.addEventListener('change', function () { b.flagship = flag.checked; touch(); });
      const others = p.roles.filter(function (r) { return r.id !== role.id; });
      const moveTo = el('select', { 'aria-label': 'Move this bullet to another role' }, [el('option', { value: '', text: 'Move to role…' })].concat(others.map(function (r) {
        return el('option', { value: r.id, text: [r.title, r.company].filter(Boolean).join(' at ') || r.id });
      })));
      moveTo.addEventListener('change', function () { if (!moveTo.value) return; p = L.moveBullet(p, b.id, moveTo.value); touch(); redraw('bullet:' + b.id); });
      const confirmHost = el('div', { 'class': 'confirm-del', hidden: 'hidden', role: 'alert' });
      const handle = el('span', { 'class': 'handle', draggable: 'true', title: 'Drag to reorder, or to another role', 'aria-hidden': 'true', text: '≡' });
      const li = el('li', { 'class': 'pbullet', 'data-bullet': b.id }, [handle, ta,
        el('div', { 'class': 'tools' }, [
          el('label', {}, [flag, el('span', { text: ' Flagship' })]),
          button('↑', { 'class': 'small', 'aria-label': 'Move bullet up', 'data-fk': 'up:' + b.id }, function () { p = L.moveBullet(p, b.id, role.id, i - 1); touch(); redraw('up:' + b.id); }),
          button('↓', { 'class': 'small', 'aria-label': 'Move bullet down', 'data-fk': 'down:' + b.id }, function () { p = L.moveBullet(p, b.id, role.id, i + 1); touch(); redraw('down:' + b.id); }),
          others.length ? moveTo : null,
          citeSpan([b.id]),
          deleteButton('this bullet', [b.id], confirmHost, function () { role.bullets.splice(role.bullets.indexOf(b), 1); touch(); redraw('add-bullet:' + role.id); })]),
        confirmHost]);
      if (i === 0) li.querySelector('[data-fk^="up:"]').disabled = true;
      if (i === role.bullets.length - 1) li.querySelector('[data-fk^="down:"]').disabled = true;
      handle.addEventListener('dragstart', function (ev) { drag = { kind: 'bullet', id: b.id }; ev.dataTransfer.effectAllowed = 'move'; ev.dataTransfer.setData('text/plain', b.text); ev.dataTransfer.setDragImage(li, 10, 10); });
      handle.addEventListener('dragend', function () { drag = null; });
      li.addEventListener('dragover', function (ev) { if (drag && drag.kind === 'bullet' && drag.id !== b.id) { ev.preventDefault(); ev.stopPropagation(); li.classList.add('drag-over'); } });
      li.addEventListener('dragleave', function () { li.classList.remove('drag-over'); });
      li.addEventListener('drop', function (ev) {
        if (!drag || drag.kind !== 'bullet') return;
        ev.preventDefault(); ev.stopPropagation();
        const id = drag.id; drag = null;
        p = L.moveBullet(p, id, role.id, i);   // the dropped bullet takes this bullet's place
        touch(); redraw('bullet:' + id);
      });
      return li;
    }
    function roleNode(role, i) {
      const confirmHost = el('div', { 'class': 'confirm-del', hidden: 'hidden', role: 'alert' });
      const ids = [role.id].concat(role.bullets.map(function (b) { return b.id; }));
      const head = el('div', { 'class': 'role-head' }, [
        el('h3', {}, [el('span', { 'class': 'handle', draggable: 'true', title: 'Drag to reorder roles', 'aria-hidden': 'true', text: '≡ ' }),
          el('span', { text: [role.company || 'Company?', role.title || 'Title?', dates(role)].join(' · ') })]),
        el('span', { 'class': 'tools' }, [
          citeSpan([role.id]),
          button(editing[role.id] ? 'Done' : 'Edit', { 'class': 'small', 'data-fk': 'edit:' + role.id, 'aria-expanded': editing[role.id] ? 'true' : 'false' }, function () { editing[role.id] = !editing[role.id]; redraw('edit:' + role.id); }),
          button('↑', { 'class': 'small', 'aria-label': 'Move role up', 'data-fk': 'rup:' + role.id }, function () { p.roles = L.moveItem(p.roles, i, i - 1); touch(); redraw('rup:' + role.id); }),
          button('↓', { 'class': 'small', 'aria-label': 'Move role down', 'data-fk': 'rdown:' + role.id }, function () { p.roles = L.moveItem(p.roles, i, i + 1); touch(); redraw('rdown:' + role.id); }),
          deleteButton('this role and its bullets', ids, confirmHost, function () { p.roles.splice(p.roles.indexOf(role), 1); touch(); redraw('add-role'); })])]);
      if (i === 0) head.querySelector('[data-fk^="rup:"]').disabled = true;
      if (i === p.roles.length - 1) head.querySelector('[data-fk^="rdown:"]').disabled = true;
      const kids = [head, confirmHost];
      if (editing[role.id]) kids.push(el('div', { 'class': 'role-edit' }, [f('Company', role, 'company'), f('Title', role, 'title'), f('Start (for example 2021-03)', role, 'start'), f('End (empty if current)', role, 'end'), f('Location', role, 'location'),
        listField('Earlier titles in this job', role, 'previous_titles', 'Separated by commas; shown after the title as (prev. …)'),
        f('Web address (shown when there are no dates)', role, 'url')]));
      kids.push(el('ul', { 'class': 'pbullets' }, role.bullets.map(function (b, j) { return bulletNode(role, b, j); })));
      const bare = !role.bullets.some(function (b) { return String(b.text || '').trim(); });
      kids.push(el('p', {}, [bare ? el('span', { 'class': 'caution no-bullets', text: 'No bullets: it will not appear on a resume. ' }) : null,
        button('+ Bullet', { 'class': 'small', 'data-fk': 'add-bullet:' + role.id }, function () {
        const b = { id: L.newId(p, role.id + '-b'), text: '', flagship: false };
        role.bullets.push(b); touch(); redraw('bullet:' + b.id);
      })]));
      const card = el('div', { 'class': 'card rolecard', 'data-role': role.id }, kids);
      head.querySelector('.handle').addEventListener('dragstart', function (ev) { drag = { kind: 'role', id: role.id }; ev.dataTransfer.effectAllowed = 'move'; ev.dataTransfer.setData('text/plain', role.title || ''); ev.dataTransfer.setDragImage(card, 10, 10); });
      head.querySelector('.handle').addEventListener('dragend', function () { drag = null; });
      card.addEventListener('dragover', function (ev) { if (drag && (drag.kind === 'bullet' || drag.id !== role.id)) { ev.preventDefault(); card.classList.add('drag-over'); } });
      card.addEventListener('dragleave', function (ev) { if (!card.contains(ev.relatedTarget)) card.classList.remove('drag-over'); });
      card.addEventListener('drop', function (ev) {
        if (!drag) return;
        ev.preventDefault();
        const d = drag; drag = null;
        if (d.kind === 'bullet') { p = L.moveBullet(p, d.id, role.id); touch(); redraw('bullet:' + d.id); }
        else { const from = p.roles.findIndex(function (r) { return r.id === d.id; }); p.roles = L.moveItem(p.roles, from, i); touch(); redraw('edit:' + d.id); }
      });
      return card;
    }

    // -- short lists of one line each: headlines, competencies --
    function lineList(key, what, plural, hint, prefix) {
      p[key] = p[key] || [];
      const rows = p[key].map(function (it) {
        return el('div', { 'class': 'item-row', 'data-item': it.id }, [
          el('div', { 'class': 'fields' }, [bound(it, 'text', { 'aria-label': what, 'data-fk': 'first:' + it.id })]),
          el('span', { 'class': 'tools' }, [button('Delete', { 'class': 'small link del', 'aria-label': 'Delete this ' + what.toLowerCase() }, function () { p[key].splice(p[key].indexOf(it), 1); touch(); redraw('add-' + key); })])]);
      });
      return el('div', { 'class': 'line-list', id: 'list-' + key }, [el('h3', { text: plural }), el('p', { 'class': 'muted', text: hint })].concat(rows).concat([
        el('p', {}, [button('+ ' + what, { 'class': 'small', 'data-fk': 'add-' + key }, function () { const it = { id: L.newId(p, prefix), text: '' }; p[key].push(it); touch(); redraw('first:' + it.id); })])]));
    }
    function projectNode(pr) {
      const bare = !pr.bullets.some(function (b) { return String(b.text || '').trim(); });
      return el('div', { 'class': 'card rolecard', 'data-item': pr.id }, [
        el('div', { 'class': 'two' }, [f('Project', pr, 'name', { 'data-fk': 'first:' + pr.id }), f('Web address', pr, 'url')]),
        el('ul', { 'class': 'pbullets' }, pr.bullets.map(function (b, i) {
          return el('li', { 'class': 'pbullet', 'data-bullet': b.id }, [bound(b, 'text', { 'class': 'line', 'aria-label': 'Bullet ' + (i + 1) + ' of ' + (pr.name || 'project'), 'data-fk': 'bullet:' + b.id }, 1),
            el('div', { 'class': 'tools' }, [button('Delete', { 'class': 'small link del', 'aria-label': 'Delete this bullet' }, function () { pr.bullets.splice(pr.bullets.indexOf(b), 1); touch(); redraw('add-bullet:' + pr.id); })])]);
        })),
        el('p', {}, [bare ? el('span', { 'class': 'caution no-bullets', text: 'No bullets: it will not appear on a resume. ' }) : null,
          button('+ Bullet', { 'class': 'small', 'data-fk': 'add-bullet:' + pr.id }, function () { const b = { id: L.newId(p, pr.id + '-b'), text: '' }; pr.bullets.push(b); touch(); redraw('bullet:' + b.id); }),
          button('Delete project', { 'class': 'small link del' }, function () { p.projects.splice(p.projects.indexOf(pr), 1); touch(); redraw('add-projects'); })])]);
    }

    // -- flat item lists: skills, education, stories, answers --
    function items(id, title, key, what, fields, make) {
      const rows = p[key].map(function (it) {
        const confirmHost = el('div', { 'class': 'confirm-del', hidden: 'hidden', role: 'alert' });
        return el('div', { 'class': 'item-row', 'data-item': it.id }, [
          el('div', { 'class': 'fields' }, fields(it)),
          el('span', { 'class': 'tools' }, [citeSpan([it.id]), deleteButton('this ' + what, [it.id], confirmHost, function () { p[key].splice(p[key].indexOf(it), 1); touch(); redraw('add-' + key); })]),
          confirmHost]);
      });
      const add = button('+ ' + what.charAt(0).toUpperCase() + what.slice(1), { 'class': 'small', 'data-fk': 'add-' + key }, function () {
        const it = make(); p[key].push(it); touch(); redraw('first:' + it.id);
      });
      return section(id, title, rows.length ? rows : [el('p', { 'class': 'muted', text: 'None yet.' })], add);
    }

    // -- lines the resume reader could not place --
    const INFO_ONLY = ['Deny pattern kept as text', 'Not shown', 'Not imported'];
    function unplacedSection() {
      if (!lost.length) return null;
      function drop(u, forget) {
        lost.splice(lost.indexOf(u), 1);
        if (forget) { stored = stored.filter(function (s) { return !(s.text === u.text && s.section === u.section); }); JK.setUnplaced(stored); JK.paintShell(); }
        redraw('h-unplaced');
      }
      return el('section', { 'class': 'psec panel', id: 'sec-unplaced', 'aria-labelledby': 'h-unplaced' }, [
        el('h2', { id: 'h-unplaced', tabindex: '-1', 'data-fk': 'h-unplaced', text: 'Lines from your resume that are not placed yet (' + lost.length + ')' }),
        el('p', { 'class': 'muted', text: 'The resume reader could not tell where these belong, so they are not in your profile. Place each one or dismiss it.' }),
        el('ul', { 'class': 'unplaced merge-list' }, lost.map(function (u) {
          const sel = el('select', { 'class': 'place-role', 'aria-label': 'Role to add this line to' }, [el('option', { value: '', text: 'Choose a role…' })].concat(p.roles.map(function (r) { return el('option', { value: r.id, text: [r.title, r.company].filter(Boolean).join(' at ') || r.id }); })));
          const asBullet = button('Add as a bullet', { 'class': 'small place-bullet', disabled: 'disabled', title: 'Choose a role first' }, function () {
            const next = L.placeBullet(p, sel.value, u.text);
            if (!next) return;
            p = next; touch(); drop(u, false);
          });
          sel.addEventListener('change', function () { asBullet.disabled = !sel.value; asBullet.title = sel.value ? '' : 'Choose a role first'; });
          const info = INFO_ONLY.indexOf(u.section) >= 0;   // a note about the import, not a line to place
          return el('li', {}, [el('p', {}, [el('span', { 'class': 'muted', text: (u.section || 'Resume') + ': ' }), el('span', { text: u.text })]),
            el('div', { 'class': 'tools' }, info ? [button('Dismiss', { 'class': 'small link dismiss' }, function () { drop(u, true); })] : [
              p.roles.length ? sel : null,
              p.roles.length ? asBullet : null,
              button('Add as a skill', { 'class': 'small place-skill' }, function () { p.skills.push({ id: L.newId(p, 'skill'), name: u.text, category: '' }); touch(); drop(u, false); }),
              button('Dismiss', { 'class': 'small link dismiss' }, function () { drop(u, true); })])]);
        }))]);
    }

    // -- re-read a resume: a merge you review --
    const fileInput = el('input', { type: 'file', id: 'reread-file', accept: '.pdf,.docx,.txt,.md,.markdown,.json,.csv,.zip', multiple: 'multiple', hidden: 'hidden', 'aria-label': 'Resume file to re-read' });
    const rereadBtn = button('Re-read a resume…', { id: 'reread' }, function () { fileInput.click(); });
    const rereadErr = el('span', { 'class': 'inline-error', role: 'alert', hidden: 'hidden' });
    const rereadModel = el('input', { type: 'checkbox', id: 'reread-model', 'aria-describedby': 'reread-model-note' });
    const rereadModelRow = el('span', { 'class': 'reread-model' }, [el('label', {}, [rereadModel, ' with my model']), el('span', { id: 'reread-model-note', 'class': 'muted', text: ' ' + JK.IMPORT_DISCLOSURE })]);
    let rereadPicked = [];
    function reread(picked) {
      rereadPicked = picked;
      action(rereadBtn, { busy: rereadModel.checked ? 'Reading with your provider…' : 'Reading…', timeout: rereadModel.checked ? JK.IMPORT_WAIT : 60000, host: rereadErr,
        run: async function (sig) {
          if (picked.some(function (x) { return x.size > JK.MAX_UPLOAD; })) return { ok: false, body: { error: 'A file is larger than 10 MB. Try a smaller one.' } };
          const files = [];
          for (const x of picked) files.push({ filename: x.name, base64: JK.toBase64(await x.arrayBuffer()) });
          return JK.readUpload(files, rereadModel.checked, sig);
        },
        done: function (draft) { fileInput.value = ''; showMerge(draft); } });
    }
    fileInput.addEventListener('change', function () {
      const picked = Array.prototype.slice.call(fileInput.files);
      if (picked.length) reread(picked);
    });
    function showMerge(draft) {
      const plan = L.mergePlan(p, draft);
      const fresh = L.reviewLines(draft.unplaced).filter(function (u) { return !lost.some(function (x) { return x.text === u.text; }); });
      mergeBox.textContent = '';
      const boxes = plan.map(function (x) {
        const c = el('input', { type: 'checkbox', 'data-key': x.key });
        c.checked = ['role', 'bullet', 'skill', 'education', 'headline', 'project', 'story', 'deny', 'ledger', 'bank'].indexOf(x.kind) >= 0;
        return { x: x, c: c };
      });
      const kids = [el('h2', { id: 'h-merge', tabindex: '-1', text: 'Review what the new file would change' })];
      if (draft.import && (draft.import.by === 'provider' || draft.import.note)) kids.push(JK.importReview(draft, function () { rereadModel.checked = true; mergeBox.textContent = ''; reread(rereadPicked); }));
      if (!plan.length) kids.push(el('p', { text: 'Nothing new was found in that file: your profile already has all of it.' }));
      else {
        kids.push(el('p', { 'class': 'muted', text: 'Nothing has changed yet. Tick what you want; additions are ticked, replacements are not. Existing items are never overwritten unless you tick the change.' }));
        kids.push(el('ul', { 'class': 'merge-list' }, boxes.map(function (b) {
          return el('li', {}, [el('label', {}, [b.c, el('span', { text: ' ' + b.x.label })]), b.x.detail ? el('span', { 'class': 'detail', text: b.x.detail }) : null]);
        })));
      }
      if (fresh.length) kids.push(el('p', { 'class': 'muted', text: fresh.length + (fresh.length === 1 ? ' line' : ' lines') + ' could not be placed and will be listed for you to place.' }));
      kids.push(el('p', { 'class': 'actions' }, [
        plan.length || fresh.length ? button('Apply the ticked changes', { id: 'merge-apply', 'class': 'primary' }, function () {
          p = L.applyMerge(p, plan, boxes.filter(function (b) { return b.c.checked; }).map(function (b) { return b.x.key; }));
          fresh.forEach(function (u) { lost.push({ section: String(u.section || ''), text: String(u.text || '') }); });
          mergeBox.textContent = '';
          touch(); redraw();
          saveNote.textContent = 'Merged into the page. Check it, then press Save.';
          saveBtn.focus();
        }) : null,
        button(plan.length ? 'Cancel' : 'Close', { id: 'merge-cancel' }, function () { mergeBox.textContent = ''; rereadBtn.focus(); })]));
      mergeBox.appendChild(el('section', { 'class': 'panel', id: 'merge', 'aria-labelledby': 'h-merge' }, kids));
      mergeBox.querySelector('h2').focus();
    }

    // -- save --
    const saveBtn = button('Save', { id: 'profile-save', 'class': 'primary' }, function () {
      saveErrors.textContent = '';
      const out = L.clone(p);
      out.roles.forEach(function (r) { r.bullets = r.bullets.filter(function (b) { return String(b.text || '').trim(); }); });
      out.skills = out.skills.filter(function (s) { return String(s.name || '').trim(); });
      // optional fields: an empty one is left out, so a profile that never used them is saved as it was
      ['headlines', 'competencies'].forEach(function (k) { out[k] = (out[k] || []).filter(function (x) { return String(x.text || '').trim(); }); if (!out[k].length) delete out[k]; });
      out.projects = (out.projects || []).filter(function (x) { return String(x.name || '').trim(); });
      out.projects.forEach(function (x) { x.bullets = x.bullets.filter(function (b) { return String(b.text || '').trim(); }); });
      if (!out.projects.length) delete out.projects;
      out.deny = (out.deny || []).filter(function (x) { return String(x || '').trim(); });
      if (!out.deny.length) delete out.deny;
      out.roles.forEach(function (r) { if (!String(r.url || '').trim()) delete r.url; if (!(r.previous_titles || []).length) delete r.previous_titles; });
      out.education.forEach(function (e) { ['location', 'status'].forEach(function (k) { if (!String(e[k] || '').trim()) delete e[k]; }); });
      const pf = out.preferences || {};
      if (pf.comp_floor === '' || pf.comp_floor === undefined) pf.comp_floor = null;
      else if (pf.comp_floor !== null) { const n = parseFloat(pf.comp_floor); pf.comp_floor = isFinite(n) ? n : pf.comp_floor; }
      let detail = [], refused = false;
      action(saveBtn, { busy: 'Saving…',
        // the revision this copy was loaded at: a save from an older copy is refused and nothing is written
        run: function (sig) { return api('PUT', '/api/profile', out, sig, revHeader()).then(function (r) { detail = (r.body && r.body.errors) || []; refused = r.status === 409 && !!(r.body && r.body.stale); return r; }); },
        failed: function () {
          if (detail.length) saveErrors.appendChild(el('ul', { 'class': 'save-errors' }, detail.map(function (e) { return el('li', { text: (e.path ? e.path + ': ' : '') + e.message }); })));
          if (refused) refreshCopy();   // reload, keeping the unsaved edits (or say it could not)
        },
        done: function (b) {
          if (b && b.revision) state.profileRev = b.revision;
          delete out.ledger;   // sent once with the save (added to claims.json), never part of the profile
          delete out.bank_import;   // the staged bullet bank was kept by the save; never part of the profile
          state.profile = L.clone(out); p = L.clone(out);
          stored = lost.map(function (u) { return { section: u.section, text: u.text }; });
          JK.setUnplaced(stored);
          dirty = false; saveBtn.disabled = true; discardBtn.disabled = true;
          JK.paintShell(); redraw();
          saveNote.textContent = 'Saved. The list is ranking again with your changes.';
          JK.loadList();
        } });
    });
    const discardBtn = button('Discard changes', { id: 'profile-discard' }, function () {
      if (stale) { state.profile = stale.profile; state.profileRev = stale.revision; stale = null; }   // the saved profile
      p = L.clone(state.profile); lost = stored.map(function (u) { return { section: u.section, text: u.text }; });
      dirty = false; saveBtn.disabled = true; discardBtn.disabled = true; saveErrors.textContent = ''; mergeBox.textContent = '';
      redraw(); saveNote.textContent = 'Changes discarded.';
    });
    saveBtn.disabled = true; discardBtn.disabled = true;

    // -- the copy and the saved profile --
    // Other panels on this screen write the profile (Build your knowledge base, Make this a bullet or a project, an
    // undo). After each write the copy is read again from the server, so a Save never sends an older copy back and
    // never drops what they saved. Unsaved edits are kept on top (lib.mergeEdits); when both changed the same item,
    // the screen says it could not keep them, and Discard loads the saved profile.
    let stale = null;
    // always sent: a save without it is refused (428); an empty one, from a copy with no revision, is refused as
    // stale (409) and the screen reloads
    function revHeader() { return { 'X-Profile-Revision': state.profileRev || '' }; }
    function refreshCopy() {
      return api('GET', '/api/profile').then(function (r) {
        if (!r.ok || gone) return false;
        if (!dirty) {
          state.profile = r.body; state.profileRev = r.revision; p = L.clone(r.body); stale = null; redraw();
          return true;
        }
        const m = L.mergeEdits(state.profile, p, r.body);
        if (m.conflicts.length) {
          stale = { profile: r.body, revision: r.revision };
          saveNote.textContent = 'Your profile changed elsewhere, and some of your unsaved edits change the same items (' +
            m.conflicts.slice(0, 3).join(', ') + '). They could not be kept: copy them, then press Discard changes to load the saved profile.';
          return false;
        }
        state.profile = r.body; state.profileRev = r.revision; p = m.profile; stale = null; redraw();
        saveNote.textContent = 'Your profile changed elsewhere. It was reloaded and your unsaved edits were kept: check them, then press Save.';
        return true;
      });
    }

    function build() {
      const c = p.contact, pf = p.preferences, home = pf.home_location = pf.home_location || { city: '', region: '', country: '', city_pattern: '' };
      pf.skip_lists = pf.skip_lists || { companies: [], titles: [], keywords: [] };
      const linkBox = el('textarea', { rows: '2' });
      linkBox.value = (c.links || []).join('\n');
      linkBox.addEventListener('input', function () { c.links = L.splitList(linkBox.value); touch(); });
      const problems = L.profileProblems(p);
      if (lost.length) root.appendChild(el('p', { 'class': 'banner caution', id: 'unplaced-banner' }, [
        el('span', { text: '⚠ ' + lost.length + (lost.length === 1 ? ' line' : ' lines') + ' from your resume ' + (lost.length === 1 ? 'is' : 'are') + ' not placed yet. ' }),
        button('Place them', { 'class': 'small', id: 'place-them' }, function () { const h = document.getElementById('h-unplaced'); h.scrollIntoView(); h.focus(); })]));
      if (problems.length) root.appendChild(el('div', { 'class': 'banner caution', id: 'profile-problems', role: 'status' }, [
        el('p', { text: '⚠ ' + problems.length + (problems.length === 1 ? ' thing looks' : ' things look') + ' wrong:' }),
        el('ul', {}, problems.map(function (x) { return el('li', { text: x }); }))]));
      root.appendChild(unplacedSection());
      root.appendChild(section('contact', 'Contact', [el('div', { 'class': 'two' }, [f('Name', c, 'name'), f('Email', c, 'email'), f('Phone', c, 'phone'), f('Location', c, 'location')]),
        el('label', { 'class': 'field' }, [el('span', { text: 'Links, one per line' }), linkBox])]));
      root.appendChild(section('summary', 'Summary', [el('label', { 'class': 'field' }, [el('span', { text: 'A few lines about you' }), bound(p, 'summary', {}, 3)]),
        lineList('headlines', 'Headline', 'Headlines', 'The line under your name: how you describe yourself, never an employer. Tailoring picks one of these and never writes its own.', 'headline'),
        lineList('competencies', 'Competency', 'Competencies', 'Optional. Shown as one line after the summary.', 'competency')]));
      root.appendChild(section('roles', 'Roles', p.roles.length ? p.roles.map(roleNode) : [el('p', { 'class': 'muted', text: 'No roles yet.' })],
        button('+ Role', { 'class': 'small', 'data-fk': 'add-role', id: 'add-role' }, function () {
          const r = { id: L.newId(p, 'role'), company: '', title: '', start: '', end: '', location: '', bullets: [] };
          p.roles.unshift(r); editing[r.id] = true; touch(); redraw('edit:' + r.id);
        })));
      root.appendChild(items('skills', 'Skills', 'skills', 'skill', function (s) { return [f('Skill', s, 'name', { 'data-fk': 'first:' + s.id }), f('Category', s, 'category')]; },
        function () { return { id: L.newId(p, 'skill'), name: '', category: '' }; }));
      root.appendChild(items('education', 'Education', 'education', 'education entry', function (e) { return [f('School', e, 'school', { 'data-fk': 'first:' + e.id }), f('Program or degree', e, 'degree'), f('Start', e, 'start'), f('End', e, 'end'), f('Location', e, 'location'), f('Status (for example incomplete)', e, 'status')]; },
        function () { return { id: L.newId(p, 'edu'), school: '', degree: '', start: '', end: '' }; }));
      p.projects = p.projects || [];
      root.appendChild(section('projects', 'Projects', p.projects.length ? p.projects.map(projectNode) : [el('p', { 'class': 'muted', text: 'None yet. Independent and open-source work goes here, not under Roles.' })],
        button('+ Project', { 'class': 'small', 'data-fk': 'add-projects' }, function () { const pr = { id: L.newId(p, 'project'), name: '', url: '', bullets: [] }; p.projects.push(pr); touch(); redraw('first:' + pr.id); })));
      root.appendChild(items('stories', 'Stories', 'stories', 'story', function (s) { return [f('Title', s, 'title', { 'data-fk': 'first:' + s.id }), f('What happened', s, 'text', {}, 3), listField('Tags', s, 'tags')]; },
        function () { return { id: L.newId(p, 'story'), title: '', text: '', tags: [] }; }));
      root.appendChild(items('answers', 'Answers', 'answers', 'answer', function (a) { return [f('Question', a, 'question', { 'data-fk': 'first:' + a.id }), f('Your answer', a, 'text', {}, 3)]; },
        function () { return { id: L.newId(p, 'answer'), question: '', text: '' }; }));
      const denyBox = el('textarea', { rows: '3', id: 'deny-list', 'aria-describedby': 'deny-note' });
      denyBox.value = (p.deny || []).join('\n');
      denyBox.addEventListener('input', function () { p.deny = denyBox.value.split('\n').map(function (x) { return x.trim(); }).filter(Boolean); touch(); grow(denyBox); });
      const hits = L.denied(p);
      root.appendChild(section('deny', 'Not true of me', [
        el('label', { 'class': 'field' }, [el('span', { text: 'Phrases that are not true of you, one per line' }), denyBox]),
        el('p', { 'class': 'muted', id: 'deny-note', text: 'A line that contains one of these is never imported, never tailored in and never printed. Each one stripped is listed here and on the pick.' }),
        hits.length ? el('div', { 'class': 'banner caution', id: 'deny-hits' }, [el('p', { text: hits.length + (hits.length === 1 ? ' line in your profile matches and is' : ' lines in your profile match and are') + ' kept off every resume:' }),
          el('ul', {}, hits.map(function (h) { return el('li', {}, [el('q', { text: h.text }), el('span', { 'class': 'muted', text: ' matches \u201c' + h.phrase + '\u201d ' }),
            button('Show it', { 'class': 'small link' }, function () { focusItem(h.id); })]); }))]) : null]));
      root.appendChild(section('prefs', 'Search preferences', [
        el('div', { 'class': 'two' }, [
          f('Role family (the kind of work you search for)', pf, 'role_family'),
          listField('Locations you will consider', pf, 'locations', 'Separated by commas; add Remote if remote is fine'),
          f('Home city (used by the Near me filter)', home, 'city'), f('Home region', home, 'region'), f('Home country', home, 'country'),
          f('Lowest level to show (for example senior)', pf, 'seniority_floor'),
          f('Salary floor', pf, 'comp_floor', { inputmode: 'numeric' }), f('Salary currency', pf, 'comp_currency')]),
        el('h3', { text: 'Never show' }),
        el('div', { 'class': 'two' }, [listField('Companies', pf.skip_lists, 'companies'), listField('Words in the title', pf.skip_lists, 'titles'), listField('Words in the posting', pf.skip_lists, 'keywords')]),
        el('p', { 'class': 'muted' }, [el('span', { text: 'Keywords and the max age of a posting are under ' }), el('a', { href: '#/sources', text: 'Sources' }), el('span', { text: '.' })])]));
      Array.prototype.forEach.call(root.querySelectorAll('textarea'), grow);
    }

    /** Scroll to an item (a role, a bullet, a project, a skill) and put the keyboard where the fix is made. */
    function focusItem(id) {
      if (!id) return;
      const role = p.roles.find(function (r) { return r.id === id; });
      const card = root.querySelector('[data-role="' + id + '"], [data-bullet="' + id + '"], [data-item="' + id + '"]') || (id === 'summary' ? document.getElementById('sec-summary') : null);
      if (!card) return;
      card.scrollIntoView({ block: 'center' });
      const bare = role && !role.bullets.some(function (b) { return String(b.text || '').trim(); });
      const at = (bare ? card.querySelector('[data-fk="add-bullet:' + id + '"]') : null) || card.querySelector('textarea, input[type="text"], button');
      if (at) at.focus();
      card.classList.add('pointed');
    }

    if (state.answerDraft) {
      const { question, text } = state.answerDraft;
      delete state.answerDraft;
      target = L.newId(p, 'answer');
      p.answers.push({ id: target, source: 'you', question, text });
      touch();
    }
    /** What was added: every bullet confirmed from an answer, with its job, the day, the answer it came from and an
        undo (the answer stays); then the answers that can still become bullets. Answers are evidence: they never
        print by themselves (core/answer_bullets.py). */
    const addedBox = el('section', { id: 'what-was-added', 'class': 'panel', 'aria-labelledby': 'h-added' });
    // the answers list takes the focus once, on arrival through the notice link; never after a confirm or an undo
    let arrival = target === WAITING;
    // what the last undo did, shown once at the top of What was added: with a project kept, the server's note
    // ("The project <name> stays: you added N other lines to it since.")
    let undoNote = '';
    // after a bullet or a project is confirmed or undone: the profile and What was added are read again
    function afterChange(b) {
      refreshCopy().then(function () {
        if (gone) return;
        if (b && b.added) paintAdded(b); else loadAdded();
      });
    }
    function paintAdded(v) {
      v = { added: v.added || [], waiting: v.waiting || [], notice: v.notice || '', places: v.places || [] };
      addedBox.textContent = '';
      const said = undoNote;
      undoNote = '';
      if (!v.added.length && !v.waiting.length && !said) { addedBox.hidden = true; return; }
      addedBox.hidden = false;
      if (said) addedBox.appendChild(el('p', { 'class': 'notice', id: 'undo-note', role: 'status', text: said }));
      // a route the hash router knows: the Profile screen, opened at the answers that can become bullets
      if (v.notice) addedBox.appendChild(el('p', { 'class': 'notice', id: 'answers-notice' }, [el('a', { href: WAITING_HREF, text: v.notice })]));
      addedBox.appendChild(el('h2', { id: 'h-added', tabindex: '-1', text: 'What was added (' + v.added.length + ')' }));
      const msg = el('p', { 'class': 'inline-error', role: 'alert', hidden: 'hidden' });
      const after = afterChange;
      function blocked() {
        if (!dirty) return false;
        msg.hidden = false; msg.textContent = 'Save or discard your profile edits first.';
        return true;
      }
      if (!v.added.length) addedBox.appendChild(el('p', { 'class': 'muted', text: 'No bullets made from answers yet.' }));
      else addedBox.appendChild(el('ul', { id: 'added-list' }, v.added.map(function (x) {
        const undo = button('Undo', { 'class': 'small link added-undo' }, function () {
          if (blocked()) return;
          action(undo, { busy: 'Removing…', host: msg, run: function (sig) { return api('POST', '/api/answer-bullets/' + encodeURIComponent(x.bullet_id) + '/undo', {}, sig); },
            done: function (b) {
              undoNote = 'Bullet removed. The answer stays.' + (b && b.note ? ' ' + b.note : '');
              JK.announce(undoNote); after(b);
            } });
        });
        return el('li', { 'data-bullet': x.bullet_id }, [el('span', { text: x.text }),
          el('span', { 'class': 'muted', text: ' — ' + (x.kind === 'project' ? 'a new project, ' + x.entry_label : 'under ' + x.entry_label) + ', added ' + (x.added || '') + ', from answer ' + x.answer_id + (x.answer_text ? ': “' + x.answer_text + '”' : '') }), undo]);
      })));
      if (v.waiting.length) {
        const head = el('h3', { id: WAITING, tabindex: '-1', text: 'Answers that can become bullets (' + v.waiting.length + ')' });
        addedBox.appendChild(head);
        if (arrival) { head.scrollIntoView({ block: 'start' }); head.focus(); }
        addedBox.appendChild(el('ul', { id: 'waiting-list' }, v.waiting.map(function (a) {
          return el('li', { 'data-answer': a.id }, [el('q', { text: a.text }), el('span', { 'class': 'muted', text: ' (' + a.state + ')' }),
            JK.makeBullet(a, v.places, function (b) { after(b); })]);
        })));
      }
      addedBox.appendChild(msg);
      arrival = false;
    }
    function loadAdded() {
      api('GET', '/api/answer-bullets').then(function (r) { if (r.ok && !gone) paintAdded(r.body); });
    }

    /** "Make this a project": for an answer about work the profile does not have yet. A draft entry (name, dates and
        one bullet, from the answer's own words; a provider may tighten only the bullet, through the fact guard) that
        the person edits and confirms. Nothing is created without the confirm. */
    function makeProject(a, done) {
      const box = el('div', { 'class': 'make-project', 'data-answer': a.id });
      const msg = el('p', { 'class': 'inline-error', role: 'alert', hidden: 'hidden' });
      const start = button('Make this a project', { 'class': 'small make-project-start' }, function () {
        action(start, { busy: 'Drafting…', host: msg, timeout: 120000,
          run: function (sig) { return api('POST', '/api/answers/' + encodeURIComponent(a.id) + '/project-draft', {}, sig); },
          done: function (d) {
            box.textContent = '';
            const name = el('input', { type: 'text', 'class': 'make-project-name', maxlength: '80', 'aria-label': 'Project name' });
            const from = el('input', { type: 'text', 'class': 'make-project-start-date', maxlength: '7', placeholder: '2021', 'aria-label': 'Start (a year, or year-month)' });
            const to = el('input', { type: 'text', 'class': 'make-project-end-date', maxlength: '7', placeholder: '2022', 'aria-label': 'End (leave empty for one date or ongoing)' });
            const ta = el('textarea', { rows: '2', 'class': 'make-project-text', maxlength: '300', 'aria-label': 'The bullet, in your words' });
            name.value = d.name; from.value = d.start; to.value = d.end; ta.value = d.text;
            const ok = button('Confirm: add this project', { 'class': 'primary small make-project-confirm' }, function () {
              action(ok, { busy: 'Adding…', host: msg,
                run: function (sig) { return api('POST', '/api/answers/' + encodeURIComponent(a.id) + '/project', { name: name.value, start: from.value, end: to.value, text: ta.value }, sig); },
                done: function (b) { JK.announce('Project added to your profile.'); done(b); } });
            });
            box.appendChild(el('p', { 'class': 'muted', text: (d.by === 'provider' ? 'The bullet was tightened by your provider. ' : 'From your answer\'s own words. ') + 'Edit it, then confirm.' + (d.fallback ? ' (The provider\'s wording was not used: ' + d.fallback + '.)' : '') }));
            [['Name', name], ['Start', from], ['End', to], ['Bullet', ta]].forEach(function (f) { box.appendChild(el('label', { 'class': 'field' }, [el('span', { text: f[0] }), f[1]])); });
            box.appendChild(el('p', { 'class': 'actions' }, [ok, button('Cancel', { 'class': 'small' }, function () { box.textContent = ''; box.appendChild(start); box.appendChild(msg); })]));
            box.appendChild(msg);
          } });
      });
      box.appendChild(start); box.appendChild(msg);
      return box;
    }

    /** Build your knowledge base: questions from your own profile, outside any posting, found by plain code. Off
        until opened; one question at a time, at most 5 in a sitting; every answer gets the shape check and its one
        follow-up; answers are evidence and print only as a bullet or project you confirm (core/kb_questions.py). */
    const kbBox = el('section', { id: 'kb-build', 'class': 'panel', 'aria-labelledby': 'h-kb' });
    function kbPost(btn, body, host, done) {
      const writes = ['answer', 'enough', 'never', 'undo'].indexOf(body.action) >= 0;
      action(btn, { busy: 'Saving…', host: host, run: function (sig) { return api('POST', '/api/kb/questions', body, sig); },
        done: function (b) { done(b); if (writes) refreshCopy(); } });   // every write: the copy is read again
    }
    function paintKb(v) {
      kbBox.textContent = '';
      kbBox.appendChild(el('h2', { id: 'h-kb', text: 'Build your knowledge base' }));
      const msg = el('p', { 'class': 'inline-error', role: 'alert', hidden: 'hidden' });
      const other = button('Tell me about something else', { 'class': 'small kb-other' }, function () { kbPost(other, { action: 'other' }, msg, paintKb); });
      if (v.saved) {
        const made = el('div', { 'class': 'kb-saved' }, [el('p', { 'class': 'muted', text: 'Saved in your profile as evidence: it counts toward your fit now and prints only once you confirm it.' })]);
        made.appendChild(v.make === 'project' ? makeProject(v.saved, afterChange) : JK.makeBullet(v.saved, v.places || [], afterChange));
        kbBox.appendChild(made);
      }
      const q = v.question;
      if (!v.open && !q) {
        const start = button('Build your knowledge base', { 'class': 'kb-open' }, function () { kbPost(start, { action: 'open' }, msg, paintKb); });
        kbBox.appendChild(el('p', { 'class': 'muted', text: 'Questions from your own profile: a job with no result, a skill no line shows. Up to 5 at a time; nothing is asked until you start.' }));
        kbBox.appendChild(el('p', { 'class': 'actions' }, [start, other]));
      } else if (!q) {
        kbBox.appendChild(el('p', { 'class': 'muted kb-done', text: v.remaining ? 'That is all for this sitting.' : 'No more questions from your profile.' }));
        const stop = button('Done', { 'class': 'small kb-not-now' }, function () { kbPost(stop, { action: 'not_now' }, msg, paintKb); });
        kbBox.appendChild(el('p', { 'class': 'actions' }, [other, stop]));
      } else {
        const exits = q.exits || { never: 'I have never done that', enough: "That's all I have" };
        if (q.id !== 'other') kbBox.appendChild(el('p', { 'class': 'muted kb-left', text: v.left + ' left in this sitting' }));
        const ta = el('textarea', { rows: '2', 'class': 'kb-text', maxlength: String(v.max_text || 300), 'aria-label': 'Your answer' });
        const sel = el('select', { 'class': 'kb-target', 'aria-label': 'Which job or project was this at?' },
          [el('option', { value: '', text: 'None of these: something not in my profile yet' })].concat((v.places || []).map(function (x) { return el('option', { value: x.id, text: x.label }); })));
        sel.value = q.target || '';
        // the entry named in the question is the app's guess: it counts as where once changed or confirmed
        let touched = false;
        sel.addEventListener('change', function () { touched = true; });
        function send(btn, act, confirmed) {
          kbPost(btn, { action: act, id: q.id, text: ta.value, target: confirmed || sel.value, target_confirmed: touched || !!confirmed }, msg, function (b) {
            JK.announce(b.saved ? 'Answer saved.' : b.question && b.question.follow_up ? 'One follow-up question.' : 'Recorded.');
            paintKb(b);
          });
        }
        const head = q.follow_up
          ? [el('p', { 'class': 'kb-so-far' }, [el('span', { 'class': 'muted', text: 'You said: ' }), el('q', { text: q.so_far })]),
             el('p', { 'class': 'kb-follow-up', text: q.follow_up_question }), el('p', { 'class': 'muted kb-reason', text: q.reason })]
          : [el('p', { 'class': 'kb-question', text: q.question })];
        const save = button(q.follow_up ? 'Add to my answer' : 'Save answer', { 'class': 'primary small kb-save' }, function () { send(save, 'answer'); });
        const offer = q.follow_up && q.offer ? button('Yes, at ' + q.offer.label, { 'class': 'small kb-offer-yes' }, function () { send(offer, 'answer', q.offer.id); }) : null;
        const enough = button(exits.enough, { 'class': 'small kb-enough' }, function () { send(enough, 'enough'); });
        const never = button(exits.never, { 'class': 'small kb-never' }, function () { send(never, 'never'); });
        const notNow = button('Not now', { 'class': 'small kb-not-now' }, function () { kbPost(notNow, { action: 'not_now' }, msg, paintKb); });
        kbBox.appendChild(el('div', { 'class': 'kb-q', 'data-gap': q.id, 'data-state': q.state || 'open' }, head.concat([
          el('p', { 'class': 'muted kb-would-add', text: q.would_add || '' }), ta,
          el('label', { 'class': 'field' }, [el('span', { text: 'Where was this?' }), sel]),
          el('p', { 'class': 'actions' }, (offer ? [offer] : []).concat([save, enough, never, notNow]))])));
        if (q.id !== 'other') kbBox.appendChild(el('p', { 'class': 'actions' }, [other]));
      }
      const d = v.declined || [];
      if (d.length) {
        kbBox.appendChild(el('h3', { text: 'Declined (' + d.length + ')' }));
        kbBox.appendChild(el('ul', { id: 'kb-declined' }, d.map(function (x) {
          const undo = x.undo ? button('Undo', { 'class': 'small link kb-undo' }, function () {   // reopens the question once
            kbPost(undo, { action: 'undo', id: x.id }, msg, function (b) { JK.announce('Question reopened.'); paintKb(b); });
          }) : null;
          return el('li', { 'data-gap': x.id }, [el('span', { text: x.label }), el('span', { 'class': 'muted', text: ' \u2014 ' + x.state }), undo]);
        })));
      }
      kbBox.appendChild(msg);
    }
    function loadKb() {
      api('POST', '/api/kb/questions', { action: 'view' }).then(function (r) { if (r.ok && !gone) paintKb(r.body); });
    }
    JK.show(
      el('div', { 'class': 'profile-head' }, [el('h1', { 'data-screen': 'profile', text: 'Profile' }), el('span', {}, [rereadBtn, rereadModelRow, fileInput, rereadErr, el('a', { href: '#/sources', text: 'Markdown pipeline import in Sources' })])]),
      el('ul', { 'class': 'section-nav', 'aria-label': 'Sections' }, SECTIONS.map(function (s) {
        return el('li', {}, [button(s[1], { 'class': 'link', 'data-sec': s[0] }, function () { const h = document.getElementById('h-' + s[0]); if (h) { h.scrollIntoView(); h.focus(); } })]);
      })),
      // room for a later lap: changes made by your own assistant will be listed here, each with an undo
      el('div', { id: 'assistant-changes', role: 'status', hidden: 'hidden' }),
      addedBox, kbBox,
      el('a', { href: '#/settings', text: 'Resume design in Settings' }), mergeBox, root,
      el('div', { 'class': 'savebar' }, [saveBtn, discardBtn, saveNote]),
      saveErrors
    );
    build();
    if (target) focusItem(target);
    loadCites();
    loadAdded();
    loadKb();
  }

  JK.route('settings', function () {
    const design = JK.resumeEditor();
    JK.show(el('h1', { text: 'Settings' }), !state.profile ? el('a', { href: '#/new', text: 'Return to setup' }) : el('a', { href: '#/profile', text: 'Profile' }), design.node);
    if (state.profile) {
      const family = el('input', { type: 'text', value: state.profile.preferences.role_family || '' });
      const note = el('p', { role: 'status' });
      const hint = el('span', { text: 'Leave blank to infer from your profile.' });
      api('POST', '/api/role-family', {}).then(r => {
        if (r.ok && r.body.inferred) {
          const name = r.body.inferred;
          family.placeholder = name[0].toUpperCase() + name.slice(1) + ' (inferred from your profile)';
          hint.textContent = 'Clear to use ' + family.placeholder + '.';
        }
      });
      const save = button('Save role family', {}, async function () {
        const updated = L.clone(state.profile);
        updated.preferences.role_family = family.value.trim();
        save.disabled = true;
        try {
          const hdr = function () { return { 'X-Profile-Revision': state.profileRev || '' }; };
          let r = await api('PUT', '/api/profile', updated, undefined, hdr());
          if (r.status === 409 && r.body && r.body.stale) {   // an older copy: read the saved profile, put the change on it, once
            const fresh = await api('GET', '/api/profile');
            if (!fresh.ok) throw Error(fresh.body.error);
            state.profile = fresh.body; state.profileRev = fresh.revision;
            updated.preferences = Object.assign({}, fresh.body.preferences, { role_family: family.value.trim() });
            Object.keys(fresh.body).forEach(function (k) { if (k !== 'preferences') updated[k] = L.clone(fresh.body[k]); });
            r = await api('PUT', '/api/profile', updated, undefined, hdr());
          }
          if (!r.ok) throw Error(r.body.error);
          if (r.body && r.body.revision) state.profileRev = r.body.revision;
          state.profile = updated;
          note.textContent = 'Role family saved.';
          JK.loadList();
        } catch (e) { note.textContent = e.message || 'Could not save role family.'; }
        finally { save.disabled = false; }
      });
      design.node.before(el('section', { 'class': 'panel' }, [
        el('label', { 'class': 'field' }, ['Target role family', family, hint]), save, note
      ]));
    }
    design.open();
    JK.dirty = design.dirty;
    function shortcut(event) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's') {
        event.preventDefault();
        design.save();
      }
    }
    document.addEventListener('keydown', shortcut);
    JK.cleanup = function () { document.removeEventListener('keydown', shortcut); design.close(); };
  });
  JK.route('profile', profileScreen);
})();
