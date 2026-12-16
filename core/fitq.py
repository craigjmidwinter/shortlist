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
"""
import json
import re
from datetime import date

from . import bullet_bank, fact_guard, fit, match, profile as profile_mod, tailor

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
    return [a for a in profile.get('answers') or [] if a.get('source') == SOURCE]


def questions(profile, posting, pid):
    """Open questions for one posting: [{row_id, requirement, status, hard, question, role}]."""
    rows = fit.rows_for(profile, posting)
    state = fit._load()
    done = set(fit._entry(state, pid).get('skipped') or [])
    done.update(fit.row_id(a['requirement']) for a in user_answers(profile) if a.get('requirement'))
    common_done = state.get('_common', {})
    gaps = [r for r in rows if r['status'] in GAPS and r['id'] not in done
            and match.requirement_topic(r['requirement']) not in common_done]
    gaps.sort(key=lambda r: (not r['hard'], GAPS.index(r['status'])))
    return [{'row_id': r['id'], 'requirement': r['requirement'], 'status': r['status'], 'hard': r['hard'],
             'question': question_text(r), 'role': _suggest_role(profile, r)} for r in gaps[:MAX_QUESTIONS]]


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


def save_answer(profile, posting, pid, row_id, text, role):
    """Add the answer to the profile and save it. Returns (answer entry, new profile)."""
    row = next((r for r in fit.rows_for(profile, posting) if r['id'] == row_id), None)
    if row is None or row['status'] not in GAPS:
        raise QuestionError('That is not an open question for this posting.', 409)
    t = _clean(text)
    role = role if isinstance(role, str) else ''
    _check(profile, t, role)
    new = json.loads(json.dumps(profile))
    entry = {'id': _new_id(set(profile_mod.all_ids(new))), 'question': question_text(row), 'text': t, 'role': role,
             'requirement': row['requirement'], 'source': SOURCE, 'added': date.today().isoformat()}
    new.setdefault('answers', []).append(entry)
    _save(new)
    return entry, new


def skip(profile, posting, pid, row_id):
    if not any(r['id'] == row_id for r in fit.rows_for(profile, posting)):
        raise QuestionError('That is not a question for this posting.', 409)
    state = fit._load()
    entry = fit._entry(state, pid)
    entry['skipped'] = list(dict.fromkeys(list(entry.get('skipped') or []) + [row_id]))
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
    a['source'] = SOURCE   # edited here, so the words are the person's own: its grounding text is the answer alone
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


def _attach(profile, body, requirement):
    """A role answer uses the existing answer list. A project bullet is its own citable KB item."""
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
    if project:
        project['bullets'].append(dict(id=aid, text=text, source=SOURCE))
    else:
        if not target:
            raise QuestionError('Choose a role or project.')
        _check(new, text, target)
        new['answers'].append(dict(id=aid, text=text, source=SOURCE, role=target, added=date.today().isoformat(),
                                   question='Have you done this? ' + requirement if requirement else 'Linked bullet',
                                   requirement=requirement))
    why = tailor.check_line(text, [aid], new, tailor._item_index(new), tailor._vocab(new), {})
    if why:
        raise QuestionError(why)
    _save(new)
    return new


def common(profile, postings, body):
    """Recheck the live filter and question before accepting a decision. Linking can stand alone."""
    ranked = [r for r in match.rank(profile, postings) if not r.below_floor or body.get('showBelow') is True]
    action = body.get('action', 'view')
    q = common_question(profile, ranked) if action != 'link' else None
    if action == 'view':
        return {'question': q, 'max_text': MAX_TEXT, 'bank': bullet_bank.page()}
    if action not in ('yes', 'no', 'skip', 'link'):
        raise QuestionError('Unknown action.')
    if action != 'link' and (not q or q['id'] != body.get('id')):
        raise QuestionError('The open question changed. Reopen the list.', 409)
    result = {'improved': []}
    if action in ('yes', 'link'):
        requirement = q['requirement'] if action == 'yes' else ''
        if 'candidate' in body:
            with bullet_bank.lock:
                lines = bullet_bank.read()
                index = body['candidate']
                if (type(index) is not int or not 0 <= index < len(lines)
                        or lines[index] != body.get('text') or body.get('impact')):
                    raise QuestionError('The bullet bank changed. Reopen the list.', 409)
                new = _attach(profile, body, requirement)
                del lines[index]
                bullet_bank.save(lines)
        else:
            new = _attach(profile, body, requirement)
        result['profile'] = new
        before = {r.posting_id: r.score for r in ranked}
        for r in match.rank(new, [j.posting for j in ranked]):
            if r.score > before[r.posting_id]:
                result['improved'].append(dict(id=r.posting_id, title=r.posting['title'], company=r.posting['company'],
                                               before=before[r.posting_id], after=r.score))
    if action != 'link':
        state = fit._load()
        state.setdefault('_common', {})[q['id']] = action
        fit._save(state)
    return result
