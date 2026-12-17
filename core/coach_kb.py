"""Interview practice feeds the knowledge base: "Save to my knowledge base" on the practice screen (module
'interview-prep', off by default).

Only the person's own words can be kept: a practice answer (a turn of a practice run the person answered, typed, or
the on-device speech text they saw and sent) or the debrief note of the session's interview round (core/interviews.py).
Never the coach's generated answer, a why, a concept, a story, a follow-up question or feedback: those are about the
topic, not the person's past (core/coach.py). The words saved are read from the stored session or round, never taken
from the request; only the one follow-up's addition is typed.

Saving, only on the click, in plain code (no model):
1. the deny list ("Not true of me") runs on the words, as on every answer; a match is refused;
2. a similar answer already in the knowledge base (core/similar.py, the same rule as the questions) is offered first,
   at most MAX_MATCHES: "Link to that one" records the link and stores no second copy; "Save as new" goes on;
3. the shape check of every question loop (core/answer_shape.py): where, when, a number; one follow-up naming what is
   missing, with its reason; at most 2 rounds; "I have never done that" saves nothing, "That's all I have" saves it as
   it stands (partial);
4. saved as an answer with source "coach", coach_session, coach_question and coach_from, and no posting: evidence on
   every posting, never printed by itself; "Make this a bullet" and "Make this a project" apply as to any answer.
What was saved or linked, and a waiting follow-up, are kept in fit.json (_coach_kb, _coach_pending). Deleting the
session keeps the answer: it belongs to the knowledge base, and its "from interview practice" label goes blank.
"""
import json
import re
from datetime import date

from . import answer_shape as shape, coach, fact_guard, fit, interviews, modules, profile as profile_mod, similar

SOURCE = 'coach'
FROM_LABEL = 'from interview practice'
KINDS = ('practice', 'debrief')
ONLY_YOURS = ('Only your own words can be saved to your knowledge base: a practice answer or a debrief note, '
              'never the coach\'s answer, feedback or questions.')


class CoachKbError(Exception):
    def __init__(self, message, code=422):
        super().__init__(message)
        self.code = code


def _round(rec):
    rid = rec.get('round_id')
    return next((r for r in interviews.listing() if rid and r.get('id') == rid), None)


def _round_label(r):
    return ('the %s round' % (r.get('kind') or 'interview')) + (' on %s' % r['scheduled_on'] if r.get('scheduled_on') else '')


def source(session_id, body):
    """The item to save: {key, kind, qid, question, text}. Raises CoachKbError when it is not the person's own words."""
    modules.require_enabled(coach.MODULE)
    rec = coach._load(session_id)
    kind = body.get('kind')
    if kind == 'practice':
        run = coach._run(rec, body.get('run_id'))
        i = body.get('turn')
        turns = run.get('turns') or []
        if type(i) is not int or not 0 <= i < len(turns) or not (turns[i].get('answer') or '').strip():
            raise CoachKbError(ONLY_YOURS)
        t = turns[i]
        return {'key': 'practice:%s:%s:%d' % (rec['id'], run['id'], i), 'kind': kind, 'qid': run.get('qid'),
                'question': t.get('ask') or '', 'text': t['answer']}
    if kind == 'debrief':
        _i, q = coach._question(rec, body.get('qid'))
        r = _round(rec)
        if r is None or not (r.get('debrief') or '').strip():
            raise CoachKbError('This session\'s interview round has no debrief note to save.', 404)
        return {'key': 'debrief:%s:%s' % (rec['id'], r['id']), 'kind': kind, 'qid': q['id'],
                'question': 'Debrief note for %s' % _round_label(r), 'text': r['debrief']}
    raise CoachKbError(ONLY_YOURS)


def _state():
    s = fit._load()
    s.setdefault('_coach_kb', {})
    s.setdefault('_coach_pending', {})
    return s


def _clean(text):
    return re.sub(r'\s+', ' ', text if isinstance(text, str) else '').strip()


def similar_answers(profile, text):
    """The answers already in the knowledge base that say much the same, closest first (core/similar.py's rule on the
    answers' own words), at most similar.MAX_MATCHES: [{answer_id, answer, label, score, shared}]."""
    mine = similar.tokens('', text)
    scored = []
    for a in profile.get('answers') or []:
        if not profile_mod.own_answer(a) or not (a.get('text') or '').strip():
            continue
        n, c = similar.overlap(mine, similar.tokens('', a['text']))
        if similar.passes(n, c):
            scored.append((-c, -n, len(scored), a))
    scored.sort(key=lambda x: x[:3])
    return [{'answer_id': a['id'], 'answer': similar.first_sentence(a['text']), 'label': answer_label(a),
             'score': round(-c, 2), 'shared': -n} for c, n, _i, a in scored[:similar.MAX_MATCHES]]


def session_label(session_id):
    """The session's label (title at company), or '' when it is gone or the module is off."""
    try:
        modules.require_enabled(coach.MODULE)
        rec = coach._load(session_id)
    except (modules.ModuleOff, coach.CoachError, OSError, ValueError):
        return ''
    return ' at '.join(x for x in (rec.get('title'), rec.get('company')) if x)


def answer_label(a):
    if a.get('source') == SOURCE:
        s = session_label(a.get('coach_session') or '')
        return FROM_LABEL + (': ' + s if s else '')
    if a.get('gap'):
        return similar.KB_LABEL
    return a.get('posting_label') or a.get('requirement') or a.get('question') or ''


def status(profile, session_id):
    """For the practice screen: what was saved or linked from this session ({key: {answer_id, linked}}), a waiting
    follow-up per key, the places an answer can belong to, and the round's debrief note when there is one."""
    modules.require_enabled(coach.MODULE)
    from . import answer_bullets
    rec = coach._load(session_id)
    st = _state()
    mine = 'practice:%s:' % rec['id'], 'debrief:%s:' % rec['id']
    r = _round(rec)
    return {'items': {k: v for k, v in st['_coach_kb'].items() if k.startswith(mine)},
            'pending': {k: shape.pending_view(v) for k, v in st['_coach_pending'].items() if k.startswith(mine)},
            'places': answer_bullets.places(profile), 'exits': shape.EXIT_LABELS,
            'debrief': {'text': r['debrief'], 'label': _round_label(r), 'key': 'debrief:%s:%s' % (rec['id'], r['id'])}
            if r and (r.get('debrief') or '').strip() else None}


def act(profile, session_id, body):
    """One step of "Save to my knowledge base". body: {action, kind, run_id, turn | qid, text, target,
    target_confirmed, answer_id}. Actions: save (the first click; after a follow-up, with the added words), new ("Save
    as new"), link ("Link to that one"), enough ("That's all I have"), never ("I have never done that": nothing saved).
    Returns (reply, saved answer or None, new profile)."""
    if not isinstance(body, dict):
        raise CoachKbError('The request body must be a JSON object.')
    src = source(session_id, body)
    action = body.get('action')
    if action not in ('save', 'new', 'link', 'enough', 'never'):
        raise CoachKbError('Unknown action.')
    state = _state()
    key = src['key']
    reply = {'key': key}
    if key in state['_coach_kb']:
        raise CoachKbError('This is already in your knowledge base.', 409)
    was = state['_coach_pending'].get(key)
    if action == 'never':
        state['_coach_pending'].pop(key, None)
        fit._save(state)
        return reply, None, profile
    text = _clean(src['text'])
    if was:
        typed = _clean(body.get('text'))
        text = _clean(shape.merge(was['text'], typed)) if typed else was['text']
    hit = fact_guard.deny_match(text, fact_guard.deny_list(profile))
    if hit:
        raise CoachKbError('That answer matches a phrase on your "Not true of me" list: %s.' % hit)
    if action == 'link':
        aid = body.get('answer_id')
        if aid not in [m['answer_id'] for m in similar_answers(profile, text)]:
            raise CoachKbError('That answer is not one of the similar ones shown. Open the page again.', 409)
        state['_coach_kb'][key] = {'answer_id': aid, 'linked': True}
        state['_coach_pending'].pop(key, None)
        fit._save(state)
        return dict(reply, linked=aid), None, profile
    if action == 'save' and not was:
        got = similar_answers(profile, text)
        if got:   # offered first; the person chooses "Link to that one" or "Save as new"
            return dict(reply, similar=got), None, profile
    target = body.get('target') if isinstance(body.get('target'), str) else ''
    if target and not any(e.get('id') == target for e in (profile.get('roles') or []) + (profile.get('projects') or [])):
        raise CoachKbError('That job or project is not in your profile.')
    target = target or (was or {}).get('target', '')
    chosen = shape.place(target, '', body.get('target_confirmed') is True or bool(was and was.get('target')))
    gaps = shape.missing(text, profile, chosen) if action in ('save', 'new') else []
    status_, again = shape.settle(2 if was else 1, gaps, shape.ENOUGH if action == 'enough' else None)
    if again:
        state['_coach_pending'][key] = {'text': text, 'missing': gaps, 'target': target,
                                        'offer': shape.offer_for(gaps, profile, target)}
        fit._save(state)
        return dict(reply, follow_up=shape.pending_view(state['_coach_pending'][key])), None, profile
    new = json.loads(json.dumps(profile))
    is_project = any(p.get('id') == target for p in new.get('projects') or [])
    aid = fit._new_id('ans-', set(profile_mod.all_ids(new)))
    entry = {'id': aid, 'question': src['question'], 'text': text, 'role': '' if is_project else target,
             'requirement': '', 'source': SOURCE, 'added': date.today().isoformat(), 'state': status_,
             'coach_session': session_id, 'coach_question': src['qid'] or '', 'coach_from': src['kind']}
    if is_project:
        entry['project'] = target
    new.setdefault('answers', []).append(entry)
    try:
        profile_mod.save(new)
    except profile_mod.ProfileError as e:
        raise CoachKbError('Could not save your answer: %s' % e)
    state['_coach_kb'][key] = {'answer_id': aid}
    state['_coach_pending'].pop(key, None)
    fit._save(state)
    return dict(reply, saved=entry), entry, new
