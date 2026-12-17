"""Fit questions: on a pick, ask about the posting's requirements that the knowledge base shows little or nothing
for, and keep each answer as a first-class knowledge-base entry the person wrote.

Questions come from the fit rows (core/fit.py: the matcher, no provider, nothing leaves the machine): a row whose
status is partial, plausible or absent is a gap. Hard requirements come first, then nice-to-haves; at most
MAX_QUESTIONS are open at once, and a skipped or answered requirement is not asked again for that posting.

An answer is saved in the profile's `answers` list (profile.json in the data folder, written by profile.save like
every other edit) as {id, question, text, role, requirement, source: "you", added}. `text` is exactly what the
person typed (surrounding and repeated white space aside); nothing is added to it and nothing is inferred from
it: no skill, no number, no employer. `role` is the job the person said it belongs to, or '' to keep it in the
knowledge base only. A role-linked answer is then a resume line like the role's own bullets: tailoring may cite
it, and core/tailor puts it on the resume word for word, cited by its id.
Skips are kept per posting in <data>/fit.json, next to the fit check's own state.

Each answer is checked for its shape (core/answer_shape.py: where, when, a number; plain code, no model). A thin one
gets ONE follow-up naming only what is missing, with the reason; the answer and the follow-up are saved together, in
the person's words. Two exits on every question and follow-up: "I have never done that" declines it, "That's all I
have" saves what was written as partial; either way it is recorded and never asked again for that posting. The
answer entry keeps its state (complete or partial); a declined question is listed with its state and an undo that
reopens it once. The job the app preselects is its guess: it counts as "where" only when the person changed or
confirmed the selector, else the follow-up asks "Was this at <role>, or somewhere else?". A sentence waiting
for its follow-up is kept under the posting's `q_pending` in fit.json, not in the profile. Common gaps use the same
check, the same follow-up and the same exits (its waiting sentence is under `_common_pending`).

A question similar to one already answered or declined (core/similar.py: word overlap, plain code) is not asked as
new. Answered before: it is shown with up to 2 such answers ("You answered something similar for <posting>") and two
choices: "Use that answer" links that answer to this requirement (answers[].links; it then counts as evidence here
too, one answer, never a copy), or "Answer anyway" asks it as usual. Declined before: it is listed with the declined
ones ("Declined on <posting>") and an undo, once, that asks it here. A match decides nothing by itself, and the counts
are shown. The posting's choices are kept in fit.json: `similar_off` (asked as usual) and `reopened`.
"""
import json
import re
from dataclasses import asdict
from datetime import date

from . import answer_bullets, answer_shape as shape, bullet_bank, fact_guard, fit, match, postings as postings_mod
from . import profile as profile_mod, similar, tailor

MAX_QUESTIONS = 5
MAX_TEXT = 300
GAPS = ('absent', 'plausible', 'partial')
SOURCE = 'you'


class QuestionError(Exception):
    def __init__(self, message, code=422):
        super().__init__(message)
        self.code = code


def question_text(row):
    req = row['requirement'].strip().rstrip('.')
    what = {'absent': 'Your profile shows nothing for this yet.',
            'plausible': 'Your profile has something close, but nothing that says it outright.',
            'partial': 'Your profile shows some of this, but not all of it.'}[row['status']]
    return ('The posting asks for: %s. %s If you have done it, say what you did in one sentence, in your own words. '
            'A number helps: how many, how big, how much faster. If you have not, skip it.' % (req, what))


def _suggest_role(profile, row):
    """The role the row's nearest evidence sits in, else ''. Only a default in the form; the person chooses."""
    roles = profile.get('roles') or []
    for i in row.get('evidence') or []:
        for r in roles:
            if r.get('id') == i or any(b.get('id') == i for b in r.get('bullets') or []):
                return r['id']
    return ''


def user_answers(profile):
    return [a for a in profile.get('answers') or [] if profile_mod.own_answer(a)]   # typed here or saved from practice


def _jobs(posting):
    """The stored postings as dicts, with this one: where a past answer or decline was made, for its label."""
    try:
        jobs = [asdict(p) for p in postings_mod.load_all()]
    except (OSError, ValueError):
        jobs = []
    pid = posting.get('posting_id') or posting.get('id')
    if pid and not any(j.get('id') == pid for j in jobs):
        jobs.append(dict(posting, id=pid))
    return jobs


def _triage(profile, posting, pid, state):
    """The posting's gaps not yet settled, in asking order, split three ways: (to ask, answered before: [(row,
    matches)], declined before: [(row, matches)]). A row the person chose to see as usual ("Answer anyway", or the
    undo of a decline made elsewhere) is asked."""
    rows = fit.rows_for(profile, posting)
    e = fit._entry(state, pid)
    done = set(e.get('skipped') or [])
    done.update(fit.row_id(a['requirement']) for a in user_answers(profile) if a.get('requirement'))
    common_done = state.get('_common', {})
    gaps = [r for r in rows if r['status'] in GAPS and r['id'] not in done
            and match.requirement_topic(r['requirement']) not in common_done]
    gaps.sort(key=lambda r: (not r['hard'], GAPS.index(r['status'])))
    off = set(e.get('similar_off') or [])
    past = None
    ask, answered, declined_ = [], [], []
    for r in gaps:
        if r['id'] in off:
            ask.append(r)
            continue
        if past is None:
            past = similar.history(profile, state, _jobs(posting))
        toks = similar.tokens(question_text(r), r['requirement'])
        got = similar.matches(toks, past, 'answered')
        if got:
            answered.append((r, got))
            continue
        got = similar.matches(toks, past, 'declined')
        if got:
            declined_.append((r, got))
            continue
        ask.append(r)
    return ask, answered, declined_


def view(profile, posting, pid):
    """The questions screen's parts in one pass: open questions, the declined list (with the ones declined before
    elsewhere), the questions answered before, and the counts of the ones not asked as new."""
    state = fit._load()
    ask, answered, declined_ = _triage(profile, posting, pid, state)
    return {'questions': _asked(profile, ask, state, pid), 'declined': _declined(profile, posting, pid, state, declined_),
            'answered_before': [_before(r, got) for r, got in answered],
            'skipped': {'answered_before': len(answered), 'declined_before': len(declined_)}}


def _before(r, got):
    return {'row_id': r['id'], 'requirement': r['requirement'], 'hard': r['hard'],
            'matches': [{'label': m['label'], 'answer_id': m['answer_id'], 'answer': m['answer'], 'score': m['score'],
                         'shared': m['shared']} for m in got]}


def questions(profile, posting, pid):
    """Open questions for one posting: [{row_id, requirement, status, hard, question, role}]."""
    state = fit._load()
    return _asked(profile, _triage(profile, posting, pid, state)[0], state, pid)


def _asked(profile, gaps, state, pid):
    pending = fit._entry(state, pid).get('q_pending') or {}
    out = []
    for r in gaps[:MAX_QUESTIONS]:
        role = _suggest_role(profile, r)
        q = {'row_id': r['id'], 'requirement': r['requirement'], 'status': r['status'], 'hard': r['hard'],
             'question': question_text(r), 'role': role, 'state': shape.OPEN, 'follow_up': False,
             'would_add': shape.would_add(profile, r['requirement'], role), 'exits': shape.EXIT_LABELS}
        if r['id'] in pending:
            q.update(shape.pending_view(pending[r['id']]))
            q['role'] = pending[r['id']].get('role', role)
        out.append(q)
    return out


def declined(profile, posting, pid):
    """The questions declined for this posting ("I have never done that"), for the answers list, then the ones not
    asked because a similar one was declined before ("Declined on <posting>"), each with its undo, once."""
    state = fit._load()
    return _declined(profile, posting, pid, state, _triage(profile, posting, pid, state)[2])


def _declined(profile, posting, pid, state, before):
    names = {r['id']: r['requirement'] for r in fit.rows_for(profile, posting)}
    e = fit._entry(state, pid)
    again = set(e.get('reopened') or [])
    return ([{'row_id': i, 'requirement': names[i], 'state': shape.DECLINED, 'undo': i not in again}
             for i in e.get('declined') or [] if i in names] +
            [{'row_id': r['id'], 'requirement': r['requirement'], 'state': shape.DECLINED, 'undo': r['id'] not in again,
              'similar': True, 'declined_on': got[0]['label'], 'like': got[0]['requirement']} for r, got in before])


def undo(profile, posting, pid, row_id):
    """Reopen a declined question, once: it is asked again; declined a second time, it stays declined. A question
    not asked because a similar one was declined before is asked here, once."""
    state = fit._load()
    e = fit._entry(state, pid)
    if row_id in (e.get('reopened') or []):
        raise QuestionError('That question was already reopened once.', 409)
    if row_id in (e.get('declined') or []):
        e['declined'] = [i for i in e['declined'] if i != row_id]
        e['skipped'] = [i for i in e.get('skipped') or [] if i != row_id]
    elif any(r['id'] == row_id for r, _got in _triage(profile, posting, pid, state)[2]):
        e['similar_off'] = list(dict.fromkeys(list(e.get('similar_off') or []) + [row_id]))
    else:
        raise QuestionError('That question is not declined.', 409)
    e['reopened'] = list(e.get('reopened') or []) + [row_id]
    state[pid] = e
    fit._save(state)


def _answered_before(profile, posting, pid, state, row_id):
    got = next((g for r, g in _triage(profile, posting, pid, state)[1] if r['id'] == row_id), None)
    if got is None:
        raise QuestionError('That question was not answered before. Reopen the list.', 409)
    return next(r for r in fit.rows_for(profile, posting) if r['id'] == row_id), got


def use_answer(profile, posting, pid, row_id, aid):
    """"Use that answer": the earlier answer counts as evidence for this requirement too. One answer, linked
    (answers[].links); nothing is copied and no second answer is stored. Returns the new profile."""
    row, got = _answered_before(profile, posting, pid, fit._load(), row_id)
    if aid not in [m['answer_id'] for m in got]:
        raise QuestionError('That answer is not one of the similar ones shown. Reopen the list.', 409)
    new = json.loads(json.dumps(profile))
    a = _find(new, aid)
    a['links'] = list(dict.fromkeys(list(a.get('links') or []) + [match.link_key(row['requirement'])]))
    _save(new)
    return new


def answer_anyway(profile, posting, pid, row_id):
    """"Answer anyway": the question is asked as usual on this posting."""
    state = fit._load()
    _answered_before(profile, posting, pid, state, row_id)
    e = fit._entry(state, pid)
    e['similar_off'] = list(dict.fromkeys(list(e.get('similar_off') or []) + [row_id]))
    state[pid] = e
    fit._save(state)


def _clean(text):
    t = re.sub(r'\s+', ' ', text if isinstance(text, str) else '').strip()
    if not t:
        raise QuestionError('Type your answer first, or skip the question.')
    if len(t) > MAX_TEXT:
        raise QuestionError('Keep the answer under %d characters.' % MAX_TEXT)
    return t


def _check(profile, text, role):
    hit = fact_guard.deny_match(text, profile.get('deny') or [])
    if hit:
        raise QuestionError('That answer matches a phrase on your "Not true of me" list: %s.' % hit)
    if role and not any(r.get('id') == role for r in profile.get('roles') or []):
        raise QuestionError('That job is not in your profile.')


def _new_id(taken):
    n = 1
    while 'ans-%d' % n in taken:
        n += 1
    return 'ans-%d' % n


def save_answer(profile, posting, pid, row_id, text, role, exit_=None, role_confirmed=False):
    """One round of an open question. The answer (with the follow-up's words, if one was asked) goes to the
    profile when it is complete, when the follow-up was answered, or with "That's all I have" (exit_ 'enough').
    role_confirmed: the person changed the job selector or confirmed it ("Yes, at <role>"); an untouched preselected
    job is the app's guess and does not count as "where".
    Returns (answer entry, new profile), or (None, profile) while the one follow-up is open."""
    row = next((r for r in fit.rows_for(profile, posting) if r['id'] == row_id), None)
    if row is None or row['status'] not in GAPS:
        raise QuestionError('That is not an open question for this posting.', 409)
    if exit_ not in (None, shape.ENOUGH):
        raise QuestionError('Unknown choice.')
    state = fit._load()
    pe = fit._entry(state, pid)
    pending = (pe.get('q_pending') or {}).get(row_id)
    typed = re.sub(r'\s+', ' ', text if isinstance(text, str) else '').strip()
    t = _clean(shape.merge(pending['text'], typed) if pending else typed)
    role = role if isinstance(role, str) else ''
    _check(profile, t, role)
    chosen = shape.place(role, _suggest_role(profile, row), role_confirmed)
    gaps = shape.missing(t, profile, chosen) if exit_ is None else []
    status, ask_again = shape.settle(2 if pending else 1, gaps, exit_)
    if ask_again:
        pe.setdefault('q_pending', {})[row_id] = {'text': t, 'missing': gaps, 'role': role,
                                                  'offer': shape.offer_for(gaps, profile, role)}
        state[pid] = pe
        fit._save(state)
        return None, profile
    new = json.loads(json.dumps(profile))
    entry = {'id': _new_id(set(profile_mod.all_ids(new))), 'question': question_text(row), 'text': t, 'role': role,
             'requirement': row['requirement'], 'source': SOURCE, 'added': date.today().isoformat(), 'state': status}
    new.setdefault('answers', []).append(entry)
    _save(new)
    if pending:
        pe['q_pending'].pop(row_id, None)
        state[pid] = pe
        fit._save(state)
    return entry, new


def skip(profile, posting, pid, row_id, exit_=None):
    """Skip a question, or decline it (exit_ 'never': "I have never done that"); it is not asked again."""
    if not any(r['id'] == row_id for r in fit.rows_for(profile, posting)):
        raise QuestionError('That is not a question for this posting.', 409)
    if exit_ not in (None, shape.NEVER):
        raise QuestionError('Unknown choice.')
    state = fit._load()
    entry = fit._entry(state, pid)
    entry['skipped'] = list(dict.fromkeys(list(entry.get('skipped') or []) + [row_id]))
    if exit_ == shape.NEVER:
        entry['declined'] = list(dict.fromkeys(list(entry.get('declined') or []) + [row_id]))
    (entry.get('q_pending') or {}).pop(row_id, None)
    state[pid] = entry
    fit._save(state)


def _find(profile, aid):
    a = next((a for a in profile.get('answers') or [] if a.get('id') == aid), None)
    if a is None:
        raise QuestionError('There is no answer with that id.', 404)
    return a


def edit_answer(profile, aid, text, role=None):
    """Change an answer's words and/or its job. Returns (old text, entry, new profile)."""
    new = json.loads(json.dumps(profile))
    a = _find(new, aid)
    old = a.get('text') or ''
    t = _clean(text)
    if role is not None:
        a['role'] = role if isinstance(role, str) else ''
    _check(new, t, a.get('role') or '')
    a['text'] = t
    a['source'] = a['source'] if a.get('source') == 'coach' else SOURCE   # edited here, so the words are the person's own: its grounding text is the answer alone
    _save(new)
    return old, a, new


def profile_answers(old, new):
    """The checks the fit-question routes apply, for a whole profile sent from the general editor (PUT /api/profile).
    Each answer of the person's own ("you") that is new or whose words changed is cleaned like a typed answer (white
    space collapsed, at most MAX_TEXT characters) and checked against the new profile's deny list. Returns
    (profile, errors, changes): the profile with the cleaned words, errors in profile.validate's form (nothing may be
    saved if there are any), and [(answer id, new text or None)] for the saved drafts: None when one of the person's
    answers was removed, lost its source or moved to another job, so lines citing it come off (tailor.sync_answer)."""
    new = json.loads(json.dumps(new))
    before = {a.get('id'): a for a in user_answers(old or {}) if isinstance(a, dict)}
    deny = fact_guard.deny_list(new)
    errors, changes, seen = [], [], set()
    for i, a in enumerate(new.get('answers') or []):
        if not isinstance(a, dict) or a.get('source') != SOURCE:
            continue
        aid, was = a.get('id'), before.get(a.get('id'))
        seen.add(aid)
        path = 'answers[%d].text' % i
        if was is not None and a.get('text') == was.get('text'):
            if (a.get('role') or '') != (was.get('role') or ''):
                changes.append((aid, None))
            continue
        try:
            t = _clean(a.get('text'))
        except QuestionError as e:
            errors.append({'path': path, 'message': str(e)})
            continue
        hit = fact_guard.deny_match(t, deny)
        if hit:
            errors.append({'path': path, 'message': 'That answer matches a phrase on your "Not true of me" list: %s.' % hit})
            continue
        a['text'] = t
        if was is not None:
            moved = (a.get('role') or '') != (was.get('role') or '')
            changes.append((aid, None if moved else t))
    changes += [(aid, None) for aid in before if aid not in seen]
    # Confirmed project lines remain editable through the general KB editor.
    previous = {b['id']: b['text'] for pr in (old or {}).get('projects', []) for b in pr['bullets']
                if b.get('source') == SOURCE}
    for i, project in enumerate(new.get('projects', [])):
        for j, b in enumerate(project['bullets']):
            if b.get('source') != SOURCE or previous.get(b['id']) == b['text']:
                continue
            try:
                b['text'] = _clean(b['text'])
                if fact_guard.deny_match(b['text'], deny):
                    raise QuestionError('That text matches your deny list.')
            except QuestionError as e:
                errors.append({'path': f'projects[{i}].bullets[{j}].text', 'message': str(e)})
    return new, errors, changes


def delete_answer(profile, aid):
    new = json.loads(json.dumps(profile))
    _find(new, aid)
    new['answers'] = [a for a in new.get('answers') or [] if a.get('id') != aid]
    _save(new)
    return new


def _save(new):
    try:
        profile_mod.save(new)
    except profile_mod.ProfileError as e:
        raise QuestionError('Could not save your answer: %s' % e)


def common_question(profile, ranked):
    """First recurring gap, counting distinct postings and breaking ties by hard requirements."""
    state = fit._load()
    done = set(state.get('_common', {}))
    done.update(match.requirement_topic(a['requirement']) for a in user_answers(profile) if a.get('requirement'))
    groups = {}
    for job in ranked:
        entry = fit._entry(state, job.posting_id)
        closed = set(entry.get('skipped') or []) | set(entry['answers'])
        for req, ids, hard, via in fit.requirements(job):
            if (ids and 'years not shown' not in via) or fit.row_id(req) in closed:
                continue
            key = match.requirement_topic(req)
            if key in done:
                continue
            g = groups.setdefault(key, dict(id=key, requirement=req, jobs=set(), hard=set()))
            g['jobs'].add(job.posting_id)
            if hard:
                g['hard'].add(job.posting_id)
    recurring = [g for g in groups.values() if len(g['jobs']) >= 2]
    if recurring:
        g = min(recurring, key=lambda x: (-len(x['jobs']), -len(x['hard']), x['id']))
        return dict(id=g['id'], requirement=g['requirement'], count=len(g['jobs']), hard=len(g['hard']))


def _attach(profile, body, requirement, status=None):
    """Save the answer in the answers list, tied to the role or project chosen (a new one if asked for). It is
    evidence: it counts toward the fit at once and becomes a resume bullet only when the person confirms one
    (core/answer_bullets.py). Returns (new profile, answer id)."""
    new = json.loads(json.dumps(profile))
    text = _clean(body.get('text'))
    if body.get('impact'):
        text = _clean(text + ' ' + _clean(body['impact']))
    deny = fact_guard.deny_list(profile)

    def checked(value):
        value = _clean(value)
        if fact_guard.deny_match(value, deny):
            raise QuestionError('That text matches your deny list.')
        return value

    checked(text)
    target = body.get('target')
    if target in ('+project', '+role'):
        name = checked(body.get('name'))
        target_id = fit._new_id(target[1:] + '-', set(profile_mod.all_ids(new)))
        if target == '+project':
            new.setdefault('projects', []).append(dict(id=target_id, name=name, url='', bullets=[]))
        else:
            company = checked(body['company']) if body.get('company') else ''
            new['roles'].append(dict(id=target_id, title=name, company=company, location='', start='', end='', bullets=[]))
        target = target_id
    aid = _new_id(set(profile_mod.all_ids(new)))
    project = next((p for p in new.get('projects', []) if p['id'] == target), None)
    if not target:
        raise QuestionError('Choose a role or project.')
    # an answer is evidence: it is kept in the answers list, tied to its job or project, and becomes a resume
    # bullet only when the person confirms one (core/answer_bullets.py)
    _check(new, text, '' if project else target)
    new.setdefault('answers', []).append(dict(
        id=aid, text=text, source=SOURCE, role='' if project else target, added=date.today().isoformat(),
        question='Have you done this? ' + requirement if requirement else 'Linked bullet', requirement=requirement,
        **({'project': target} if project else {}), **({'state': status} if status else {})))
    why = tailor.check_line(text, [aid], new, tailor._item_index(new), tailor._vocab(new), {}, evidence_ok=True)
    if why:
        raise QuestionError(why)
    _save(new)
    return new, aid


def common_declined():
    """Common gaps declined with "I have never done that", for the answers list: each with an undo, once."""
    state = fit._load()
    names, again = state.get('_common_req') or {}, set(state.get('_common_reopened') or [])
    return [{'id': k, 'requirement': names.get(k, k), 'state': shape.DECLINED, 'undo': k not in again}
            for k, v in sorted((state.get('_common') or {}).items()) if v == 'no']


def common_undo(key):
    """Reopen a declined common gap, once: it is asked again when it still recurs."""
    state = fit._load()
    if not isinstance(key, str) or (state.get('_common') or {}).get(key) != 'no':
        raise QuestionError('That question is not declined.', 409)
    if key in (state.get('_common_reopened') or []):
        raise QuestionError('That question was already reopened once.', 409)
    state['_common'].pop(key)
    (state.get('_common_state') or {}).pop(key, None)
    state['_common_reopened'] = list(state.get('_common_reopened') or []) + [key]
    fit._save(state)
    return common_declined()


def common(profile, postings, body):
    """Recheck the live filter and question before accepting a decision. Linking can stand alone."""
    ranked = [r for r in match.rank(profile, postings) if not r.below_floor or body.get('showBelow') is True]
    action = body.get('action', 'view')
    if action == 'undo':
        return {'improved': [], 'declined': common_undo(body.get('id'))}
    q = common_question(profile, ranked) if action != 'link' else None
    state = fit._load()
    pending = state.get('_common_pending') or {}
    near = ''
    if q:
        # the matched role, preselected in the target field: the app's guess, which is not "where" by itself
        near = fit._row_role(profile, {'evidence': fit._near(profile, q['requirement'])}) or ''
        q.update(state=shape.OPEN, follow_up=False, would_add=shape.would_add(profile, q['requirement'], near),
                 exits=shape.EXIT_LABELS, target=near)
        if q['id'] in pending:
            q.update(shape.pending_view(pending[q['id']]))
    if action == 'view':
        return {'question': q, 'max_text': MAX_TEXT, 'bank': bullet_bank.page(), 'declined': common_declined()}
    if action not in ('yes', 'no', 'skip', 'link', 'enough'):
        raise QuestionError('Unknown action.')
    if action != 'link' and (not q or q['id'] != body.get('id')):
        raise QuestionError('The open question changed. Reopen the list.', 409)
    result = {'improved': []}
    status = None
    if action in ('yes', 'enough') and 'candidate' not in body:
        # the shape check: a thin answer gets one follow-up naming only what is missing; the answer and its
        # follow-up are saved together. "That's all I have" (enough) saves what was written as partial.
        was = pending.get(q['id'])
        typed = shape.merge(body.get('text') if isinstance(body.get('text'), str) else '',
                            body.get('impact') if isinstance(body.get('impact'), str) else '')
        text = shape.merge(was['text'], typed) if was else typed
        if not text.strip():
            raise QuestionError('Type your answer first, or choose "I have never done that".')
        text = _clean(text)
        target = body.get('target') if isinstance(body.get('target'), str) else ''
        chosen = shape.place(target, near, body.get('target_confirmed'))
        gaps = shape.missing(text, profile, chosen) if action == 'yes' else []
        status, ask_again = shape.settle(2 if was else 1, gaps, shape.ENOUGH if action == 'enough' else None)
        if ask_again:
            if fact_guard.deny_match(text, fact_guard.deny_list(profile)):
                raise QuestionError('That text matches your deny list.')
            state.setdefault('_common_pending', {})[q['id']] = {'text': text, 'missing': gaps,
                                                                'offer': shape.offer_for(gaps, profile, target)}
            fit._save(state)
            q.update(shape.pending_view(state['_common_pending'][q['id']]))
            return {'improved': [], 'question': q, 'follow_up': shape.pending_view(state['_common_pending'][q['id']])}
        body = dict(body, text=text, impact='')
    if action in ('yes', 'link', 'enough'):
        requirement = q['requirement'] if action != 'link' else ''
        if 'candidate' in body:
            with bullet_bank.lock:
                lines = bullet_bank.read()
                index = body['candidate']
                if (type(index) is not int or not 0 <= index < len(lines)
                        or lines[index] != body.get('text') or body.get('impact')):
                    raise QuestionError('The bullet bank changed. Reopen the list.', 409)
                new, aid = _attach(profile, body, requirement)
                del lines[index]
                bullet_bank.save(lines)
        else:
            new, aid = _attach(profile, body, requirement, status)
        result['profile'] = new
        # "Make this a bullet": the answer prints only as a bullet the person confirms
        result['saved'] = next(a for a in new['answers'] if a['id'] == aid)
        result['places'] = answer_bullets.places(new)
        before = {r.posting_id: r.score for r in ranked}
        for r in match.rank(new, [j.posting for j in ranked]):
            if r.score > before[r.posting_id]:
                result['improved'].append(dict(id=r.posting_id, title=r.posting['title'], company=r.posting['company'],
                                               before=before[r.posting_id], after=r.score))
    if action != 'link':
        state = fit._load()
        state.setdefault('_common', {})[q['id']] = 'yes' if action == 'enough' else action
        state.setdefault('_common_req', {})[q['id']] = q['requirement']
        # complete, partial, or declined ("I have never done that": no); a skip is only a skip
        state.setdefault('_common_state', {})[q['id']] = status or (shape.DECLINED if action == 'no' else
                                                                    shape.COMPLETE if action == 'yes' else 'skipped')
        (state.get('_common_pending') or {}).pop(q['id'], None)
        fit._save(state)
    return result
