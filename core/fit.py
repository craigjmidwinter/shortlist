"""Fit check: a per-posting requirement matrix, derived on every read, plus a small question loop.

Rows come from the matcher (core/match.py), so nothing here needs a provider and nothing leaves the machine.
One row per stated requirement, status evidenced | partial | plausible | absent, evidence = profile ids.
A citation to an id that is not in the profile is rejected. Coverage is computed from the rows when asked
for and is never stored. Only 'plausible' rows may produce questions: at most MAX_QUESTIONS per posting in total,
each asked at most MAX_ASKS times (the second as a follow-up when the first answer was unclear). An 'absent' hard requirement is a plain-language dismissal signal.

The user's answers (yes with a short evidence sentence, or no) are stored per row in <data>/fit.json
(with the round counter). A 'yes' is offered back as a proposal; the profile changes only in confirm().
confirm() adds the person's own sentence as a bullet, and a skill only when the person typed one: the posting's
wording is offered as a placeholder (skill_hint) and is never written to the profile.
"""
import hashlib
import json
import os
import re
import tempfile
from datetime import date
from pathlib import Path

from . import fact_guard, match, paths, profile as profile_mod
from .tailor import trim_to_pages   # the one shared trim order (tailor, fill, export); exported here for callers

STATUSES = ('evidenced', 'partial', 'plausible', 'absent')
MAX_QUESTIONS = 5
MAX_ASKS = 2   # each question is asked at most twice: the second time as a follow-up to an unclear answer
MAX_EVIDENCE = 300
MAX_EVIDENCE_IDS = 3
MAX_SKILL = 60


class FitError(Exception):
    """A rule was broken. .code is the HTTP status the server should answer with."""

    def __init__(self, message, code=422):
        super().__init__(message)
        self.code = code


# ---- rows ---------------------------------------------------------------

def row_id(requirement):
    return 'r' + hashlib.sha1(requirement.strip().lower().encode('utf-8')).hexdigest()[:10]


def make_row(profile, requirement, status, evidence=(), hard=True, via=''):
    """Build one row. Raises FitError for an unknown status or for evidence ids not in the profile."""
    if status not in STATUSES:
        raise FitError('Unknown status "%s".' % status)
    known = profile_mod.all_ids(profile)
    bad = [i for i in evidence if i not in known]
    if bad:
        raise FitError('The evidence cites %s, which %s not in your profile.' % (', '.join(bad), 'is' if len(bad) == 1 else 'are'))
    if status in ('evidenced', 'partial') and not evidence:
        raise FitError('A row marked %s must cite at least one profile entry.' % status)
    return {'id': row_id(requirement), 'requirement': requirement, 'status': status,
            'evidence': list(evidence), 'hard': bool(hard), 'via': via}


def _near(profile, requirement):
    """Ids of profile entries that share a content word with the requirement (adjacent experience)."""
    want = match._stems(requirement)
    scored = []
    for iid, _kind, txt, parent in match._items(profile):
        n = len(want & match._stems(txt))
        if n:
            scored.append((-n, iid, parent))
    scored.sort()
    out = []
    for _n, iid, parent in scored:
        for x in (iid, parent):
            if x and x not in out:
                out.append(x)
    return out[:MAX_EVIDENCE_IDS]


def rows_for(profile, posting):
    """The matrix rows for a posting dict, from the matcher. Deterministic; reads nothing from disk."""
    r = match.rank(profile, [posting], include_hidden=True)[0]
    rows = []
    for req, ids, hard, via in requirements(r):
        if ids:
            status = 'partial' if 'years not shown' in via else 'evidenced'
        else:
            ids = _near(profile, req)
            status = 'plausible' if ids else 'absent'
        rows.append(make_row(profile, req, status, ids, hard, via))
    return rows


def requirements(r):
    """One row per requirement, hard first. Aggregation needs no nearest-item search."""
    seen = set()
    for group, hard in ((r.matched, True), (r.missing, True), (r.nice_to_have, False)):
        for item in group:
            m = item if isinstance(item, dict) else {'requirement': item}
            req = m.get('requirement')
            if not req or row_id(req) in seen:
                continue
            seen.add(row_id(req))
            yield req, m.get('ids') or [], hard, m.get('via', '')


def check_rows(profile, rows):
    """Re-validate rows from any source (for example a provider's): every citation must exist in the profile."""
    return [make_row(profile, r.get('requirement', ''), r.get('status'), r.get('evidence') or [], r.get('hard', True), r.get('via', ''))
            for r in rows]


def coverage(rows):
    """Derived from the rows, every time. Hard rows only; partial counts half. None when there are none."""
    hard = [r for r in rows if r['hard']]
    counts = {s: sum(1 for r in rows if r['status'] == s) for s in STATUSES}
    if not hard:
        return {'percent': None, 'hard_total': 0, 'counts': counts}
    pts = sum(1.0 if r['status'] == 'evidenced' else 0.5 if r['status'] == 'partial' else 0.0 for r in hard)
    return {'percent': round(100 * pts / len(hard)), 'hard_total': len(hard), 'counts': counts}


def dismissal(rows):
    """A plain-language signal when a hard requirement has nothing at all behind it."""
    absent = [r['requirement'] for r in rows if r['hard'] and r['status'] == 'absent']
    if not absent:
        return {'signal': False, 'message': '', 'requirements': []}
    one = len(absent) == 1
    msg = ('The posting asks for %s that your profile shows nothing for: %s. '
           'This may not be a good fit, so consider skipping it unless you can add real experience.'
           % ('a requirement' if one else '%d requirements' % len(absent), '; '.join(absent)))
    return {'signal': True, 'message': msg, 'requirements': absent}


# ---- storage ------------------------------------------------------------

def path():
    return paths.data_dir() / 'fit.json'


def _load():
    try:
        data = json.loads(path().read_text('utf-8'))
    except (OSError, ValueError):
        return {}
    p = data.get('postings') if isinstance(data, dict) else None
    return p if isinstance(p, dict) else {}


def _save(state):
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix='.fit-', suffix='.json')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as fh:
            json.dump({'schema': 1, 'postings': state}, fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write('\n')
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _entry(state, pid):
    e = state.get(pid)
    if not isinstance(e, dict):
        e = {}
    e.setdefault('asked', [])
    e.setdefault('asks', {})
    e.setdefault('answers', {})
    return e


# ---- the loop -----------------------------------------------------------

def _open_ids(rows, entry, done=()):
    """Row ids to ask now: at most MAX_QUESTIONS per posting in total. The set is the first plausible rows and is
    kept once chosen; answered rows leave it, and no other row ever takes their place."""
    plaus = [r['id'] for r in rows if r['status'] == 'plausible' and match.requirement_topic(r['requirement']) not in done]
    chosen = [i for i in entry['asked'] if isinstance(i, str)] or plaus[:MAX_QUESTIONS]
    return [i for i in chosen[:MAX_QUESTIONS] if i in plaus and i not in entry['answers']]


def proposal(profile, row, answer):
    """What a 'yes' would add to the profile. Pure: it changes nothing."""
    roles = profile.get('roles') or []
    role_id = None
    for i in row.get('evidence') or []:
        if any(r.get('id') == i for r in roles):
            role_id = i
            break
        for r in roles:
            if any(b.get('id') == i for b in r.get('bullets') or []):
                role_id = r['id']
                break
        if role_id:
            break
    if role_id is None and roles:
        role_id = roles[0].get('id')
    vocab = match._vocab(profile, {})
    terms = [t for t in vocab if match._term_rx(t).search(row['requirement'])]
    have = {(s.get('name') or '').lower() for s in profile.get('skills') or []}
    hint = next((t for t in terms if t not in have), None)
    text = answer.get('evidence', '')
    # skill_hint is the posting's wording, shown only as a placeholder: a skill is added only if the person types it
    if role_id:
        return {'kind': 'bullet', 'role_id': role_id, 'text': text, 'skill_hint': hint or ''}
    return {'kind': 'skill', 'role_id': None, 'text': text, 'skill_hint': hint or row['requirement'][:MAX_SKILL]}


def view(profile, posting, pid=None):
    """The whole fit check for one posting, computed now from the profile, the posting and fit.json."""
    pid = pid or posting.get('posting_id') or posting.get('id')
    rows = rows_for(profile, posting)
    state = _load()
    entry = _entry(state, pid)
    open_ids = _open_ids(rows, entry, state.get('_common', {}))
    by = {r['id']: r for r in rows}
    out_rows = []
    for r in rows:
        r = dict(r)
        a = entry['answers'].get(r['id'])
        r['answer'] = {'answer': a['answer'], 'evidence': a.get('evidence', ''), 'confirmed': bool(a.get('confirmed'))} if a else None
        out_rows.append(r)
    props = []
    for rid, a in entry['answers'].items():
        if a.get('answer') == 'yes' and not a.get('confirmed') and rid in by:
            props.append(dict(proposal(profile, by[rid], a), row_id=rid, requirement=by[rid]['requirement']))
    return {'posting_id': pid, 'rows': out_rows, 'coverage': coverage(rows), 'dismissal': dismissal(rows),
            'questions': [{'row_id': i, 'requirement': by[i]['requirement'], 'evidence': by[i]['evidence'],
                           'follow_up': entry['asks'].get(i, 0) >= 1} for i in open_ids],
            'max_asks': MAX_ASKS, 'max_questions': MAX_QUESTIONS,
            'done': not open_ids, 'proposals': props}


def answer(profile, posting, row_id_, ans, evidence='', pid=None):
    """Record yes (with a short evidence sentence) or no for one open question. Never touches the profile."""
    pid = pid or posting.get('posting_id') or posting.get('id')
    if ans not in ('yes', 'no', 'unclear'):
        raise FitError('Answer yes, no or not sure.')
    evidence = re.sub(r'\s+', ' ', str(evidence or '')).strip()
    if ans == 'yes' and not evidence:
        raise FitError('Add a short sentence saying what you did.')
    if len(evidence) > MAX_EVIDENCE:
        raise FitError('Keep the sentence under %d characters.' % MAX_EVIDENCE)
    rows = rows_for(profile, posting)
    state = _load()
    entry = _entry(state, pid)
    open_ids = _open_ids(rows, entry, state.get('_common', {}))
    if row_id_ in entry['answers']:
        raise FitError('That question is already answered.', 409)
    if row_id_ not in open_ids:
        raise FitError('That is not an open question for this posting.', 409)
    entry['asked'] = open_ids + [i for i in entry['answers'] if i not in open_ids]
    entry['asked'] = list(dict.fromkeys(entry['asked'] + [row_id_]))[:MAX_QUESTIONS]
    asks = entry['asks'].get(row_id_, 0) + 1
    entry['asks'][row_id_] = asks
    state[pid] = entry
    if ans == 'unclear':
        if asks >= MAX_ASKS:
            raise FitError('This question was already asked twice. Answer yes or no.', 422)
        _save(state)    # stays open once more, as a follow-up
        return view(profile, posting, pid)
    entry['answers'][row_id_] = {'answer': ans, 'evidence': evidence if ans == 'yes' else '', 'asks': asks,
                                 'confirmed': False, 'new_ids': []}
    _save(state)
    return view(profile, posting, pid)


def _new_id(prefix, taken):
    n = 1
    while '%s%d' % (prefix, n) in taken:
        n += 1
    return '%s%d' % (prefix, n)


def confirm(profile, posting, row_id_, text=None, role_id=None, pid=None, skill=None):
    """Add a 'yes' answer to the profile (a new bullet and/or skill with new ids). Only this call writes the profile.
    The bullet is the person's own sentence; a skill is added only when the person typed one (`skill`), never from
    the posting's wording."""
    pid = pid or posting.get('posting_id') or posting.get('id')
    state = _load()
    entry = _entry(state, pid)
    a = entry['answers'].get(row_id_)
    if not a or a.get('answer') != 'yes':
        raise FitError('There is no yes answer waiting to be added for that row.', 409)
    if a.get('confirmed'):
        raise FitError('That answer was already added to your profile.', 409)
    row = next((r for r in rows_for(profile, posting) if r['id'] == row_id_), None)
    req = row['requirement'] if row else ''
    prop = proposal(profile, row or {'evidence': [], 'requirement': req}, a)
    if text is not None:
        t = re.sub(r'\s+', ' ', str(text)).strip()
        if not t or len(t) > MAX_EVIDENCE:
            raise FitError('The sentence must be 1 to %d characters.' % MAX_EVIDENCE)
        prop['text'] = t
    if role_id:
        if not any(r.get('id') == role_id for r in profile.get('roles') or []):
            raise FitError('That role is not in your profile.')
        prop['kind'], prop['role_id'] = 'bullet', role_id
    typed = re.sub(r'\s+', ' ', skill if isinstance(skill, str) else '').strip()
    if len(typed) > MAX_SKILL:
        raise FitError('Keep the skill under %d characters.' % MAX_SKILL)
    if prop['kind'] == 'skill' and not typed:
        raise FitError('Type the skill in your own words to add it.')
    deny = profile.get('deny') or []
    for words in ([prop['text']] if prop['kind'] == 'bullet' else []) + ([typed] if typed else []):
        hit = fact_guard.deny_match(words, deny)
        if hit:
            raise FitError('That matches a phrase on your "Not true of me" list: %s.' % hit)
    new = json.loads(json.dumps(profile))
    taken = set(profile_mod.all_ids(new))
    added = []
    if prop['kind'] == 'bullet':
        role = next(r for r in new['roles'] if r.get('id') == prop['role_id'])
        bid = _new_id(role['id'] + '-b', taken)
        taken.add(bid)
        role.setdefault('bullets', []).append({'id': bid, 'text': prop['text'], 'flagship': False})
        added.append(bid)
    if typed and not any((s.get('name') or '').lower() == typed.lower() for s in new.get('skills') or []):
        sid = _new_id('skill-fit-', taken)
        new.setdefault('skills', []).append({'id': sid, 'name': typed, 'category': ''})
        added.append(sid)
    try:
        profile_mod.save(new)
    except profile_mod.ProfileError as e:
        raise FitError('Could not add that to your profile: %s' % e, 422)
    a['confirmed'], a['new_ids'] = True, added
    a['confirmed_on'] = date.today().isoformat()
    state[pid] = entry
    _save(state)
    return added, new
