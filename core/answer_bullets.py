"""Answers are evidence, not resume copy: an answer becomes a resume bullet only when the person confirms a draft.

An answer the person wrote in any of the three question loops (core/fit.py, core/fitq.py) is kept in the profile's
`answers` list. It counts toward the fit and requirement coverage at once (core/match.py), and it never prints on a
resume or cover note by itself: every printing path drops a line that cites an answer (core/tailor.without_answers),
and a tailored line citing one is refused (core/tailor.check_line).

"Make this a bullet" drafts one bullet from a complete or partial answer:
- with no model: the answer's own words, trimmed to one bullet, under the role (or project) it was matched to;
- with a provider set: the provider may tighten the wording, and the fact guard must pass: every number, name, tool
  and date in the bullet appears in the answer or the role or project it was matched to. If it does not, the no-model draft is used.
The person edits it and confirms. Only then does it join that role in the profile, as an ordinary bullet with
`answer` (the answer's id, its cite) and `added` (the day). It ranks like any other bullet, with no boost. The Fit
check's "yes becomes a bullet after you confirm" uses this same path (fit.confirm). "What was added" lists every
confirmed bullet with an undo, which removes the bullet and keeps the answer.
"""
import json
import re
from datetime import date

from . import fact_guard, profile as profile_mod

MAX_BULLET = 300     # the same cap as an answer
ONE_BULLET = 240     # a draft longer than this is cut at a sentence end


class BulletError(Exception):
    def __init__(self, message, code=422):
        super().__init__(message)
        self.code = code


def answer_ids(profile):
    return {a.get('id') for a in profile.get('answers') or [] if a.get('id')}


def _legacy_line(profile, aid):
    """(project, line) for a project line Common gaps wrote before answers became evidence, or (None, None)."""
    for pr in profile.get('projects') or []:
        for b in pr.get('bullets') or []:
            if b.get('id') == aid and b.get('source') == 'you' and not b.get('answer'):
                return pr, b
    return None, None


def _answer(profile, aid):
    a = next((x for x in profile.get('answers') or [] if x.get('id') == aid), None)
    if a is None:
        pr, b = _legacy_line(profile, aid)
        if b is not None:   # read as the answer it was; it is moved into the answers list only on confirm
            a = {'id': aid, 'text': b.get('text') or '', 'source': 'you', 'role': '', 'project': pr.get('id'),
                 'question': 'Linked bullet', 'requirement': ''}
    if a is None or not (a.get('text') or '').strip():
        raise BulletError('There is no answer with that id.', 404)
    return a


def _adopt(new, aid):
    """On confirm, a legacy project line becomes the answer it always was (same id, same words), so the new bullet
    can cite it. Nothing else is converted, and nothing without the person."""
    pr, b = _legacy_line(new, aid)
    if b is None:
        return
    pr['bullets'].remove(b)
    new.setdefault('answers', []).append({'id': aid, 'question': 'Linked bullet', 'text': b.get('text') or '',
                                          'role': '', 'project': pr.get('id'), 'requirement': '', 'source': 'you'})


def bullet_of(profile, aid):
    """(entry id, bullet) of the confirmed bullet that came from the answer, or (None, None)."""
    for e in (profile.get('roles') or []) + (profile.get('projects') or []):
        for b in e.get('bullets') or []:
            if b.get('answer') == aid:
                return e.get('id'), b
    return None, None


def target(profile, answer):
    """The role or project the answer was matched to (its L3 where), else ''."""
    for key, kind in (('role', 'roles'), ('project', 'projects')):
        v = answer.get(key)
        if v and any(e.get('id') == v for e in profile.get(kind) or []):
            return v
    return ''


def trim(text):
    """The answer's own words as one bullet: white space collapsed, cut at the last sentence end that fits."""
    t = re.sub(r'\s+', ' ', text or '').strip()
    if len(t) > ONE_BULLET:
        cut = max(t.rfind('. ', 0, ONE_BULLET), t.rfind('; ', 0, ONE_BULLET))
        t = t[:cut + 1] if cut > 40 else t[:ONE_BULLET].rsplit(' ', 1)[0]
    return t


# a chatty opening line ("Sure! Here is a tighter bullet:") is never the bullet
_CHATTER = re.compile(r"^(?:sure\b|here(?:'s|\u2019s|\s+is|\s+are)\b)", re.I)


def reply_bullet(text):
    """The bullet in a provider reply: the first line left after skipping blank lines and leading chatter (a line that
    ends with a colon or starts like "Here is" or "Sure"), without a list mark. '' when nothing is left."""
    lines = [re.sub(r'^\s*(?:[-*\u2022]|\d+[.)])\s*', '', x).strip() for x in (text or '').splitlines()]
    lines = [x for x in lines if x]
    while lines and (lines[0].endswith(':') or _CHATTER.match(lines[0])):
        lines.pop(0)
    return lines[0] if lines else ''


PROMPT = ('Rewrite this answer as ONE resume bullet in the past tense, at most 30 words. Use only facts in the answer: '
          'do not add any number, name, tool, date or claim that is not in it. Reply with the bullet alone.\n\n'
          'Answer: %s\n')


def matched_text(profile, answer):
    """The words of the role or project the answer was matched to: its title, company, dates and place (or name and
    link) and its lines. '' when it has none."""
    eid = target(profile, answer)
    for e in (profile.get('roles') or []) + (profile.get('projects') or []):
        if eid and e.get('id') == eid:
            head = ' '.join(str(e.get(k) or '') for k in ('title', 'company', 'location', 'start', 'end', 'name', 'url'))
            return '\n'.join([head] + [b.get('text') or '' for b in e.get('bullets') or []])
    return ''


def grounded(text, answer, profile):
    """'' when every number, name, tool and date in `text` appears in the answer or in the role or project it was
    matched to (not anywhere else in the profile), else the reason."""
    from . import tailor
    sources = [answer.get('text') or '', matched_text(profile, answer)]
    problems = fact_guard.check_lines([text], fact_guard.Sources(sources))
    if problems:
        kind, tok, _ctx = problems[0]
        return 'it brings in a %s that is not in the answer or its job or project: %s' % (kind, tok)
    joined = ' \n'.join(sources)
    for term in sorted(tailor._vocab(profile)):
        if tailor._has_term(text, term) and not tailor._has_term(joined, term):
            return 'it names a skill that is not in the answer or its job or project: %s' % term
    return ''


def draft(profile, aid, provider=None, answer=None):
    """The proposed bullet: {answer_id, text, target, by ('answer' or 'provider'), fallback ('' or why the
    provider's wording was not used)}. Pure: it changes nothing. `answer`: an answer not yet in the profile (the
    Fit check keeps its yes answers in fit.json until confirm), as {text, role}."""
    a = answer if answer is not None else _answer(profile, aid)
    plain = trim(a['text'])
    out = {'answer_id': aid, 'text': plain, 'target': target(profile, a), 'by': 'answer', 'fallback': ''}
    if provider is None:
        return out
    try:
        comp = provider.complete(PROMPT % a['text'])
        if getattr(comp, 'truncated', False):
            raise ValueError('the reply was cut off')
        text = reply_bullet(getattr(comp, 'text', '') or '')
    except Exception as e:   # any provider failure: the person still gets the no-model draft
        out['fallback'] = 'the provider failed: %s' % str(e)[:120]
        return out
    why = 'the provider gave no bullet' if not text else 'it is too long' if len(text) > MAX_BULLET else \
        grounded(text, a, profile)
    if why:
        out['fallback'] = why
        return out
    return dict(out, text=text, by='provider')


def _new_id(prefix, taken):
    n = 1
    while '%s%d' % (prefix, n) in taken:
        n += 1
    return '%s%d' % (prefix, n)


def add(new, aid, text, entry_id):
    """Put the confirmed bullet into `new` (a profile being changed) under the role or project. Returns its id."""
    _answer(new, aid)
    _adopt(new, aid)
    a = _answer(new, aid)
    if bullet_of(new, aid)[0]:
        raise BulletError('That answer is already a bullet.', 409)
    t = re.sub(r'\s+', ' ', text if isinstance(text, str) else '').strip()
    if not t:
        raise BulletError('Write the bullet first.')
    if len(t) > MAX_BULLET:
        raise BulletError('Keep the bullet under %d characters.' % MAX_BULLET)
    hit = fact_guard.deny_match(t, fact_guard.deny_list(new))
    if hit:
        raise BulletError('That matches a phrase on your "Not true of me" list: %s.' % hit)
    entry_id = entry_id or target(new, a)
    role = next((r for r in new.get('roles') or [] if r.get('id') == entry_id), None)
    project = next((p for p in new.get('projects') or [] if p.get('id') == entry_id), None)
    if role is None and project is None:
        raise BulletError('Choose the job or project this bullet belongs to.')
    bid = _new_id(entry_id + '-b', set(profile_mod.all_ids(new)))
    if role is not None:
        role.setdefault('bullets', []).append({'id': bid, 'text': t, 'flagship': False, 'answer': aid,
                                               'added': date.today().isoformat()})
    else:
        project.setdefault('bullets', []).append({'id': bid, 'text': t, 'source': 'you', 'answer': aid,
                                                  'added': date.today().isoformat()})
    return bid


def _save(new):
    try:
        profile_mod.save(new)
    except profile_mod.ProfileError as e:
        raise BulletError('Could not save the bullet: %s' % e)


def confirm(profile, aid, text, entry_id=''):
    """The person confirmed the bullet: it joins the role (or project) in the profile. Returns (bullet id, profile)."""
    new = json.loads(json.dumps(profile))
    bid = add(new, aid, text, entry_id)
    _save(new)
    return bid, new


def undo(profile, bid):
    """Remove a bullet that came from an answer; the answer stays. Returns the new profile (see undo_note)."""
    return undo_note(profile, bid)[0]


def undo_note(profile, bid):
    """Remove the one line that came from an answer, matched by its bullet id; the answer stays. A project made from
    an answer ("Make this a project") goes too only when nothing else is in it: lines the person added to it since
    stay, with the project, and the note says so. Returns (new profile, note: '' or a sentence for the person)."""
    new = json.loads(json.dumps(profile))
    for e in (new.get('roles') or []) + (new.get('projects') or []):
        for b in list(e.get('bullets') or []):
            if b.get('id') != bid:
                continue
            if not b.get('answer'):
                raise BulletError('That bullet did not come from an answer.', 409)
            e['bullets'].remove(b)   # only this line, by its id
            note = ''
            made = e.get('answer') and e.get('answer') == b.get('answer') and e in (new.get('projects') or [])
            if made and not e['bullets']:
                new['projects'].remove(e)   # nothing else in it: the project L5 created goes
                for a in new.get('answers') or []:   # the answer stays, no longer tied to a project that is gone
                    if a.get('id') == b['answer'] and a.get('project') == e.get('id'):
                        a.pop('project')
            elif made:
                e.pop('answer')   # it holds the person's own lines now: it is theirs, and a later undo never removes it
                n = len(e['bullets'])
                note = 'The project %s stays: you added %d other line%s to it since.' % (e.get('name') or e.get('id'), n, '' if n == 1 else 's')
            _save(new)
            return new, note
    raise BulletError('There is no bullet with that id.', 404)


# ---- "Make this a project": an answer about work the profile does not have yet ---------------------------------

_YEAR4 = re.compile(r'\b(?:19|20)\d{2}\b')
_CAP = r"([A-Z][\w&.'\-]*(?:\s+[A-Z][\w&.'\-]*)*)"
# the verbs and joining words match in any case; the name itself must start with a capital
_NAME_MADE = re.compile(r"^(?i:(?:i\s+)?(?:built|made|wrote|created|started|launched|ran|designed|founded|organi[sz]ed|"
                        r"developed|set\s+up)\s+(?:the\s+|a\s+|an\s+)?)" + _CAP)
_NAME_CALLED = re.compile(r"\b(?i:called|named)\s+" + _CAP)
_NAME_AT = re.compile(r"\b(?i:at|for|with|on)\s+(?i:the\s+)?" + _CAP)


def project_name(text):
    """A name for the project, from the answer's own words: a capitalised name right after the verb it starts with
    ("Built Shift Board, ..."), or after called/named, or after at/for/with/on; else its first words."""
    t = (text or '').strip()
    for rx in (_NAME_MADE, _NAME_CALLED, _NAME_AT):
        for m in rx.finditer(t):
            words = m.group(1).rstrip('.').split()
            if words and words[0].casefold() not in shape_months():
                return ' '.join(words)[:80]
    first = re.split(r'[.;:,]', re.sub(r'\s+', ' ', text or '').strip())[0]
    return ' '.join(first.split()[:6])[:80]


def shape_months():
    from . import answer_shape
    return answer_shape._MONTHS


def project_dates(text):
    """(start, end) from the years the answer names: the first and the last ('' when it names one year or none for
    the end; ('', '') with none)."""
    years = sorted(set(_YEAR4.findall(text or '')))
    if not years:
        return '', ''
    return years[0], (years[-1] if len(years) > 1 else '')


def project_draft(profile, aid, provider=None):
    """The proposed project: {answer_id, name, start, end, text, by, fallback}. Name and dates come from the answer's
    own words; only the bullet may be tightened by a provider, through the same guard (answer only: there is no
    matched entry yet). Pure: it changes nothing."""
    a = _answer(profile, aid)
    start, end = project_dates(a['text'])
    b = draft(profile, aid, provider, answer={'text': a['text'], 'role': '', 'project': ''})
    return {'answer_id': aid, 'name': project_name(a['text']), 'start': start, 'end': end, 'text': b['text'],
            'by': b['by'], 'fallback': b['fallback']}


def confirm_project(profile, aid, name, start, end, text):
    """The person confirmed the project: it is added with its one bullet, citing the answer, and the answer is tied
    to it. Returns (bullet id, profile)."""
    new = json.loads(json.dumps(profile))
    a = _answer(new, aid)
    if bullet_of(new, aid)[0]:
        raise BulletError('That answer is already a bullet.', 409)
    n = re.sub(r'\s+', ' ', name if isinstance(name, str) else '').strip()
    if not n or len(n) > 80:
        raise BulletError('Give the project a name of 1 to 80 characters.')
    dates = []
    for v in (start, end):
        v = (v if isinstance(v, str) else '').strip()
        if v and not re.fullmatch(r'(?:19|20)\d{2}(?:-(?:0[1-9]|1[0-2]))?', v):
            raise BulletError('Write a date as a year (2021) or a year and month (2021-04).')
        dates.append(v)
    hit = fact_guard.deny_match(n, fact_guard.deny_list(new))
    if hit:
        raise BulletError('That matches a phrase on your "Not true of me" list: %s.' % hit)
    pid = _new_id('project-', set(profile_mod.all_ids(new)))
    project = {'id': pid, 'name': n, 'url': '', 'bullets': [], 'answer': aid}
    if dates[0]:
        project['start'] = dates[0]
    if dates[1]:
        project['end'] = dates[1]
    new.setdefault('projects', []).append(project)
    if not a.get('role') and not a.get('project'):
        a['project'] = pid
    bid = add(new, aid, text, pid)
    _save(new)
    return bid, new


def _label(e):
    if 'company' in e or 'title' in e:
        return ' at '.join(x for x in (e.get('title'), e.get('company')) if x) or e.get('id')
    return e.get('name') or e.get('id')


def added(profile):
    """What was added: [{bullet_id, text, entry_id, entry_label, added, answer_id, answer_text}], newest first."""
    texts = {a.get('id'): a.get('text') or '' for a in profile.get('answers') or []}
    out = []
    for e in (profile.get('roles') or []) + (profile.get('projects') or []):
        for b in e.get('bullets') or []:
            if b.get('answer'):
                out.append({'bullet_id': b['id'], 'text': b.get('text') or '', 'entry_id': e.get('id'),
                            'entry_label': _label(e), 'added': b.get('added') or '', 'answer_id': b['answer'],
                            'answer_text': texts.get(b['answer'], ''),
                            'kind': 'project' if e.get('answer') == b['answer'] and 'name' in e else 'bullet'})
    return sorted(out, key=lambda x: x['added'], reverse=True)


def waiting(profile):
    """The person's answers (source "you", with words) that have not become bullets yet, with any project line
    Common gaps wrote before answers became evidence."""
    done = {b['answer_id'] for b in added(profile)}
    out = [a for a in profile.get('answers') or [] if profile_mod.own_answer(a) and (a.get('text') or '').strip()
           and a.get('id') not in done]
    for pr in profile.get('projects') or []:
        for b in pr.get('bullets') or []:
            if b.get('source') == 'you' and not b.get('answer') and (b.get('text') or '').strip():
                out.append(_answer(profile, b['id']))
    return out


def notice(profile):
    n = len(waiting(profile))
    return '' if not n else '%d answer%s can become bullets' % (n, '' if n == 1 else 's')


def places(profile):
    """The jobs and projects a bullet can go under: [{id, label}]."""
    return [{'id': e['id'], 'label': _label(e)} for e in (profile.get('roles') or []) + (profile.get('projects') or [])
            if e.get('id')]


def view(profile):
    """The "What was added" list, the answers waiting to become bullets, the notice and the jobs and projects a
    bullet can go under."""
    return {'added': added(profile), 'notice': notice(profile), 'places': places(profile),
            'waiting': [{'id': a['id'], 'text': a['text'], 'requirement': a.get('requirement') or '',
                         'target': target(profile, a), 'state': a.get('state') or 'complete'} for a in waiting(profile)]}
