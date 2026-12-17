"""Build your knowledge base: questions from the person's own profile, outside any posting (Profile screen, opt-in).

Gaps are found by plain code, never a model:
- role-no-outcome   a role with no bullet carrying a result word or a number;
- role-no-number    a role with result words but no bullet carrying a number;
- role-thin         the most recent role, with fewer than 3 bullets;
- skill-unused      a skill in the skills list that no bullet or project line uses;
- skill-unquantified a skill some line uses, but never with a number;
- project-no-outcome a project with no line carrying a result word or a number.
Each gap has a stable id, '<kind>:<entry id>'. The order: the most recent role first, then the other roles (newest
first), then skills, then projects. One question at a time, at most MAX_SITTING in one sitting. "Tell me about
something else" (OTHER) is an open question that names no entry.

Every answer goes through the L3 shape check unchanged (core/answer_shape.py): where, when, a number; one follow-up
with its reason; at most 2 rounds; "I have never done that" and "That's all I have". An entry named in the question
is the app's guess: it counts as where only when the person confirms it ("Was this at <role>?") or names it.
Answers are evidence (core/answer_bullets.py): kept in the profile's answers list with no posting id, counted toward
fit on every posting, never printed by themselves. "Not now" ends the sitting; a declined gap closes for good, with
one undo; an answered or declined gap never comes back. State lives in fit.json under _kb_*.
"""
import json
import re
from datetime import date

from . import answer_shape as shape, fact_guard, fit, profile as profile_mod

MAX_SITTING = 5
OTHER = 'other'
MAX_TEXT = 300

RESULT = re.compile(
    r"\b(?:cut|cutting|reduc\w*|increas\w*|improv\w*|rais\w*|sav\w*|grew|grow\w*|halv\w*|doubl\w*|tripl\w*|faster|"
    r"fewer|lower\w*|higher|remov\w*|eliminat\w*|prevent\w*|won|adopted|ended|result\w*|so that|boost\w*|lift\w*)\b",
    re.I)

QUESTIONS = {
    'role-no-outcome': 'At %s, what did your work lead to: what got better, faster or cheaper?',
    'role-no-number': 'At %s, what changed because of your work, and by how much?',
    'role-thin': 'At %s, what else did you do that is worth a bullet?',
    'skill-unused': 'Where did you use %s, and what came of it?',
    'skill-unquantified': 'Where did you use %s, and how much did it change: how many, how big, how much faster?',
    'project-no-outcome': 'What came of %s: who used it, and what changed?',
}
OTHER_QUESTION = 'Tell me about something else: work your profile does not have yet. What did you do, where, when, and what came of it?'


class KbError(Exception):
    def __init__(self, message, code=422):
        super().__init__(message)
        self.code = code


def _outcome(text):
    return shape.has_number(text or '') or bool(RESULT.search(text or ''))


def _uses(text, name):
    return bool(name) and re.search(r'(?<![\w+#.])%s(?![\w+#])' % re.escape(name.casefold()), (text or '').casefold())


def _newness(r):
    return (not r.get('end'), r.get('end') or '', r.get('start') or '')


def _lines(profile):
    """(entry id, text) for every role and project line the profile holds."""
    out = []
    for e in (profile.get('roles') or []) + (profile.get('projects') or []):
        out += [(e.get('id'), b.get('text') or '') for b in e.get('bullets') or [] if (b.get('text') or '').strip()]
    return out


def find(profile):
    """Every gap in the profile, in asking order: [{id, kind, entry, label, question, target}]."""
    out = []
    roles = sorted([r for r in profile.get('roles') or [] if r.get('id')], key=_newness, reverse=True)
    for i, r in enumerate(roles):
        name = shape.label(profile, r['id'])
        texts = [b.get('text') or '' for b in r.get('bullets') or [] if (b.get('text') or '').strip()]
        kinds = []
        if not any(_outcome(t) for t in texts):
            kinds.append('role-no-outcome')
        elif not any(shape.has_number(t) for t in texts):
            kinds.append('role-no-number')
        if i == 0 and len(texts) < 3:
            kinds.append('role-thin')
        out += [_gap(k, r['id'], name, r['id']) for k in kinds]
    lines = _lines(profile)
    for s in profile.get('skills') or []:
        name = (s.get('name') or '').strip()
        if not s.get('id') or not name:
            continue
        used = [(eid, t) for eid, t in lines if _uses(t, name)]
        if not used:
            out.append(_gap('skill-unused', s['id'], name, ''))
        elif not any(shape.has_number(t) for _e, t in used):
            out.append(_gap('skill-unquantified', s['id'], name, used[0][0] or ''))
    for p in profile.get('projects') or []:
        texts = [b.get('text') or '' for b in p.get('bullets') or [] if (b.get('text') or '').strip()]
        if p.get('id') and not any(_outcome(t) for t in texts):
            out.append(_gap('project-no-outcome', p['id'], p.get('name') or p['id'], p['id']))
    return out


def _gap(kind, entry, name, target):
    return {'id': '%s:%s' % (kind, entry), 'kind': kind, 'entry': entry, 'label': name, 'question': QUESTIONS[kind] % name,
            'target': target}


def counts(profile):
    """{kind: number of gaps} for a profile (the evidence the spec asks for)."""
    out = {}
    for g in find(profile):
        out[g['kind']] = out.get(g['kind'], 0) + 1
    return out


# ---- the flow -----------------------------------------------------------------------------------------------

def _state():
    s = fit._load()
    for k, v in (('_kb_state', {}), ('_kb_pending', {}), ('_kb_reopened', []), ('_kb_sitting', {})):
        s.setdefault(k, v)
    return s


def closed(state):
    """Gap ids that never come back: answered (complete or partial) or declined."""
    return set(state['_kb_state'])


def _open(profile, state):
    return [g for g in find(profile) if g['id'] not in closed(state)]


def _other():
    return {'id': OTHER, 'kind': OTHER, 'entry': '', 'label': '', 'question': OTHER_QUESTION, 'target': ''}


def _ask(profile, g, state):
    q = dict(g, state=shape.OPEN, follow_up=False, exits=shape.EXIT_LABELS,
             would_add=_would_add(profile, g))
    if g['id'] in state['_kb_pending']:
        q.update(shape.pending_view(state['_kb_pending'][g['id']]))
    return q


def _would_add(profile, g):
    if g['kind'] == OTHER:
        return 'Would add: an answer in your knowledge base, which you can make into a project.'
    name = shape.label(profile, g['target']) if g['target'] else ''
    if name:
        return 'Would add: an answer you can make into a bullet under %s.' % name
    return 'Would add: an answer in your knowledge base, which you can make into a bullet.'


def declined(state):
    return [{'id': gid, 'state': shape.DECLINED, 'undo': gid not in state['_kb_reopened']}
            for gid, st in state['_kb_state'].items() if st == shape.DECLINED]


def view(profile, state=None, other=False):
    """The flow as the screen shows it: the next question (None when the sitting is over or nothing is open), how
    many are left in this sitting, the declined list, and the open question for something else."""
    state = state or _state()
    sitting = state['_kb_sitting']
    left = max(0, MAX_SITTING - int(sitting.get('asked', 0))) if sitting.get('open') else 0
    gaps = _open(profile, state)
    labels = {g['id']: g['label'] for g in find(profile)}
    q = None
    if other or OTHER in state['_kb_pending']:
        q = _ask(profile, _other(), state)
    elif left and gaps:
        q = _ask(profile, gaps[0], state)
    return {'open': bool(sitting.get('open')), 'question': q, 'left': left, 'remaining': len(gaps),
            'declined': [dict(d, label=labels.get(d['id'], d['id'])) for d in declined(state)],
            'other_question': OTHER_QUESTION, 'max_sitting': MAX_SITTING, 'max_text': MAX_TEXT}


def _clean(text):
    t = re.sub(r'\s+', ' ', text if isinstance(text, str) else '').strip()
    if len(t) > MAX_TEXT:
        raise KbError('Keep the answer under %d characters.' % MAX_TEXT)
    return t


def _gap_by_id(profile, gid):
    if gid == OTHER:
        return _other()
    return next((g for g in find(profile) if g['id'] == gid), None)


def act(profile, body):
    """One step of the flow. body: {action, id, text, target, target_confirmed}. Actions: open (start a sitting),
    not_now (end it), other (ask the open question), answer, enough ("That's all I have"), never ("I have never done
    that"), undo (reopen a declined gap, once). Returns (view, saved answer or None, new profile)."""
    action = body.get('action') if isinstance(body, dict) else None
    state = _state()
    if action == 'open':
        state['_kb_sitting'] = {'open': True, 'asked': 0}
        fit._save(state)
        return view(profile, state), None, profile
    if action == 'not_now':
        state['_kb_sitting'] = {'open': False, 'asked': 0}
        state['_kb_pending'].pop(OTHER, None)
        fit._save(state)
        return view(profile, state), None, profile
    if action == 'other':
        return view(profile, state, other=True), None, profile
    gid = body.get('id')
    if action == 'undo':
        if state['_kb_state'].get(gid) != shape.DECLINED or gid in state['_kb_reopened']:
            raise KbError('That question cannot be reopened.', 409)
        del state['_kb_state'][gid]
        state['_kb_reopened'].append(gid)
        fit._save(state)
        return view(profile, state), None, profile
    if action not in ('answer', 'enough', 'never'):
        raise KbError('Unknown action.')
    g = _gap_by_id(profile, gid)
    if g is None or (gid != OTHER and gid in closed(state)):
        raise KbError('That question is not open. Reopen the list.', 409)
    if gid != OTHER and not (state['_kb_sitting'].get('open') and view(profile, state)['question'] and
                             view(profile, state)['question']['id'] == gid):
        raise KbError('That question is not the one being asked. Reopen the list.', 409)
    if action == 'never':
        state['_kb_pending'].pop(gid, None)
        if gid != OTHER:
            state['_kb_state'][gid] = shape.DECLINED
            state['_kb_sitting']['asked'] = int(state['_kb_sitting'].get('asked', 0)) + 1
        fit._save(state)
        return view(profile, state), None, profile
    was = state['_kb_pending'].get(gid)
    text = _clean(shape.merge(was['text'], _clean(body.get('text'))) if was else body.get('text'))
    if not text:
        raise KbError('Type your answer first, or choose "I have never done that".')
    hit = fact_guard.deny_match(text, fact_guard.deny_list(profile))
    if hit:
        raise KbError('That answer matches a phrase on your "Not true of me" list: %s.' % hit)
    target = body.get('target') if isinstance(body.get('target'), str) else ''
    if target and not any(e.get('id') == target for e in (profile.get('roles') or []) + (profile.get('projects') or [])):
        raise KbError('That job or project is not in your profile.')
    chosen = shape.place(target, g['target'], body.get('target_confirmed') is True)
    gaps = shape.missing(text, profile, chosen) if action == 'answer' else []
    status, again = shape.settle(2 if was else 1, gaps, shape.ENOUGH if action == 'enough' else None)
    if again:
        state['_kb_pending'][gid] = {'text': text, 'missing': gaps, 'offer': shape.offer_for(gaps, profile, target)}
        fit._save(state)
        return view(profile, state), None, profile
    new = json.loads(json.dumps(profile))
    is_project = any(p.get('id') == target for p in new.get('projects') or [])
    aid = fit._new_id('ans-', set(profile_mod.all_ids(new)))
    entry = {'id': aid, 'question': g['question'], 'text': text, 'role': '' if is_project else target,
             'requirement': g['label'] if g['kind'].startswith('skill') else '', 'source': 'you',
             'added': date.today().isoformat(), 'state': status, 'gap': gid}
    if is_project:
        entry['project'] = target
    new.setdefault('answers', []).append(entry)
    try:
        profile_mod.save(new)
    except profile_mod.ProfileError as e:
        raise KbError('Could not save your answer: %s' % e)
    state['_kb_pending'].pop(gid, None)
    if gid != OTHER:
        state['_kb_state'][gid] = status
        state['_kb_sitting']['asked'] = int(state['_kb_sitting'].get('asked', 0)) + 1
    fit._save(state)
    return view(new, state), entry, new
