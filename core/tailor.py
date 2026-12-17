"""Tailor: draft a resume and cover note for one posting from the profile, and nothing else.

tailor(profile, posting, provider) -> Draft. The provider is asked for JSON in which every line cites profile
item ids. Every line is then fact-checked here; a line that cites nothing, cites an unknown id, or brings in a
number, employer, skill or name its cited items do not hold is REJECTED: it is listed in Draft.rejected with
its text and the reason, and it is never rendered. trim_to_pages() (alias trim(); also core.fit.trim_to_pages) keeps a draft inside a page budget by the one shared order.
draft_to_profile() gives a profile-shaped dict holding only the chosen items, for core/render_resume.

Draft shape (all plain JSON types):
  posting_id, summary {text, cites}, roles [{role_id, bullets [{text, cites, flagship}]}], skills [ids],
  education [ids], cover [{text, cites, sentences [{text, cites}]}], rejected [{section, text, reason}],
  ask [stems of what the posting asks for], trimmed [{text, reason}], notice (text),
  added [{text, cites, kind, reason}]: lines fill() placed from the profile as written, because the page had room.
  fill_stats {available, added, available_by_kind, added_by_kind, stop, measure, measure_note, max_pages}: fill()'s diagnostic,
  counts and a stop reason only (FILL_STOPS), never line text.
Every profile role is kept in the draft (a role may end with no bullets), so the work history has no gap.
fill() runs before trim(): the model's choice is often short, so the person's own unused bullets, skills and
education are added back, word for word and cited by their own ids, until the page limit is reached.
"""
import copy
import datetime
import hashlib
import json
import os
import re
import string
import tempfile
from dataclasses import dataclass, field, asdict
from pathlib import Path

from . import fact_guard, match, paths
from . import profile as profile_mod
from .provider import ProviderOff, ProviderError

PROMPT_PATH = Path(__file__).resolve().parent / 'prompts' / 'tailor.md'
MAX_POSTING_CHARS = 12000

# Line budget, calibrated against real A4 renders of both templates (tests/tailor_test.py): the main column holds
# about LINES_PER_PAGE lines per page and a bullet wraps at BULLET_CHARS. Erring low keeps drafts inside the page limit.
LINES_PER_PAGE = 45
BULLET_CHARS = 64
# trim_to_pages() takes projects and skills off before any role drops below ROLE_FLOOR bullets; skills the posting does not
# ask for go down to SKILL_FLOOR before then; fill() brings each role to ROLE_FLOOR (or all it has) first
# With a profile, reserve this floor for every role before emergency export cuts.
ROLE_FLOOR = 3
SKILL_FLOOR = 12
HEADER_LINES = 4
# The one-column layout (classic) is wider and denser: measured on Letter at its 10.2 pt, a page holds 49 lines of
# about 105 characters. These are rounded down so the estimate stays on the safe side (tests/resume_depth_test.py).
CLASSIC_LINES_PER_PAGE = 46
CLASSIC_CHARS = 92


class TailorError(Exception):
    """A plain-sentence failure the caller can show as is."""


@dataclass
class Draft:
    posting_id: str = ''
    summary: dict = field(default_factory=lambda: {'text': '', 'cites': []})
    roles: list = field(default_factory=list)
    skills: list = field(default_factory=list)
    education: list = field(default_factory=list)
    cover: list = field(default_factory=list)
    rejected: list = field(default_factory=list)
    ask: list = field(default_factory=list)
    trimmed: list = field(default_factory=list)
    notice: str = ''
    headline: dict = field(default_factory=dict)   # {'id', 'text', 'cites'}: one of the person's own headlines
    max_pages: int = 2                             # 3 only when the person allowed a third page
    added: list = field(default_factory=list)      # what fill() placed from the profile, as written
    fill_stats: dict = field(default_factory=dict) # fill()'s diagnostic: counts and a stop reason only, never text
    projects_cut: list = field(default_factory=list)  # project bullet ids trim() took off this draft's page

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        if not isinstance(d, dict):
            raise TailorError('The saved draft is not a JSON object.')
        out = cls()
        for k in asdict(out):
            if k in d:
                setattr(out, k, copy.deepcopy(d[k]))
        if not isinstance(out.summary, dict) or not isinstance(out.roles, list):
            raise TailorError('The saved draft has the wrong shape.')
        return out


# ---- profile items ---------------------------------------------------------

def _item_index(profile):
    """id -> {'text': searchable text, 'role': parent role id or None, 'kind': ..., 'flagship': bool}."""
    idx = {}
    for r in profile.get('roles') or []:
        rtext = ' '.join(str(r.get(k) or '') for k in ('company', 'title', 'location', 'start', 'end'))
        idx[r['id']] = {'text': rtext, 'role': r['id'], 'kind': 'role', 'flagship': False}
        for b in r.get('bullets') or []:
            idx[b['id']] = {'text': (b.get('text') or '') + ' ' + rtext, 'role': r['id'], 'kind': 'bullet',
                            'flagship': bool(b.get('flagship'))}
    for s in profile.get('skills') or []:
        idx[s['id']] = {'text': '%s %s' % (s.get('name') or '', s.get('category') or ''), 'role': None,
                        'kind': 'skill', 'flagship': False}
    for e in profile.get('education') or []:
        idx[e['id']] = {'text': ' '.join(str(e.get(k) or '') for k in ('school', 'degree', 'start', 'end')),
                        'role': None, 'kind': 'education', 'flagship': False}
    for s in profile.get('stories') or []:
        idx[s['id']] = {'text': '%s %s' % (s.get('title') or '', s.get('text') or ''), 'role': None,
                        'kind': 'story', 'flagship': False}
    roles = {r['id'] for r in profile.get('roles') or []}
    for a in profile.get('answers') or []:
        # an answer the person tied to a job (core/fitq.py) sits under that job like its own bullets; its text is
        # what the person typed, so a line citing it is grounded by it alone (the question is not a source)
        rid = a.get('role') if a.get('role') in roles else None
        text = (a.get('text') or '') if profile_mod.own_answer(a) else '%s %s' % (a.get('question') or '', a.get('text') or '')
        idx[a['id']] = {'text': text + (' ' + idx[rid]['text'] if rid else ''), 'role': rid, 'kind': 'answer', 'flagship': False}
    # optional lists: a tailored line may cite them like any other item
    for h in profile.get('headlines') or []:
        idx[h['id']] = {'text': h.get('text') or '', 'role': None, 'kind': 'headline', 'flagship': False}
    for c in profile.get('competencies') or []:
        idx[c['id']] = {'text': c.get('text') or '', 'role': None, 'kind': 'competency', 'flagship': False}
    for pr in profile.get('projects') or []:
        ptext = '%s %s' % (pr.get('name') or '', pr.get('url') or '')
        idx[pr['id']] = {'text': ptext, 'role': None, 'kind': 'project', 'flagship': False}
        for b in pr.get('bullets') or []:
            idx[b['id']] = {'text': (b.get('text') or '') + ' ' + ptext, 'role': None, 'kind': 'project-bullet', 'flagship': False}
            if is_answer_line(b):
                idx[b['id']]['evidence'] = True
    for r in profile.get('roles') or []:
        extra = ' '.join([str(t) for t in r.get('previous_titles') or []] + [str(r.get('url') or '')]).strip()
        if extra:
            idx[r['id']]['text'] += ' ' + extra
    return idx


# ---- answers are evidence (core/answer_bullets.py) ---------------------------------------------------------

EVIDENCE_REASON = 'it rests on an answer, which is evidence only: make it a bullet to print it'


def is_answer_line(b):
    """A project line Common gaps wrote before answers became evidence: the person's words, never confirmed as a
    bullet. It counts toward the fit like an answer and, like an answer, it never prints."""
    return isinstance(b, dict) and b.get('source') == 'you' and not b.get('answer')


def evidence_ids(profile):
    """Ids a printed line may never cite: every answer, and every unconfirmed answer line on a project."""
    out = {a.get('id') for a in profile.get('answers') or [] if isinstance(a, dict) and a.get('id')}
    out.update(b.get('id') for pr in profile.get('projects') or [] for b in pr.get('bullets') or [] if is_answer_line(b))
    return out


def without_evidence(draft, profile):
    """A copy of the draft without any line that cites an answer: a draft made before answers became evidence
    stops printing them. Each removal is named in `trimmed`."""
    ev = evidence_ids(profile)
    d = Draft.from_dict(draft.to_dict())

    def bad(x):
        return bool(ev.intersection(x.get('cites') or []))
    for r in d.roles:
        gone = [b for b in r['bullets'] if bad(b)]
        if gone:
            r['bullets'] = [b for b in r['bullets'] if not bad(b)]
            d.trimmed.extend({'text': b['text'], 'reason': EVIDENCE_REASON} for b in gone)
    d.roles = [r for r in d.roles if r['bullets'] or r.get('compact')]
    if bad(d.summary):
        d.trimmed.append({'text': d.summary.get('text') or '', 'reason': EVIDENCE_REASON})
        d.summary = {'text': '', 'cites': []}
    paras = []
    for c in d.cover:
        sents = c.get('sentences') or [{'text': c.get('text') or '', 'cites': c.get('cites') or []}]
        kept = [x for x in sents if not bad(x)]
        if len(kept) != len(sents):
            d.trimmed.extend({'text': x['text'], 'reason': EVIDENCE_REASON} for x in sents if bad(x))
            if not kept:
                continue
            cites = []
            for x in kept:
                cites.extend(i for i in x.get('cites') or [] if i not in cites)
            c = {'text': ' '.join(x['text'] for x in kept), 'cites': cites, 'sentences': kept}
        paras.append(c)
    d.cover = paras
    d.added = [x for x in d.added if not bad(x)]
    return d


def edu_label(e):
    """The words an education entry shows on the resume: degree, school, place and status."""
    return ', '.join(str(x) for x in (e.get('degree'), e.get('school'), e.get('location'), e.get('status')) if x)


def _items_text(profile):
    # an item on the deny list is never offered to the model (build_draft and the renderer refuse it as well)
    deny = fact_guard.deny_list(profile)
    if deny:
        def ok(t):
            return not fact_guard.deny_match(t, deny)
        profile = dict(profile)
        profile['skills'] = [x for x in profile.get('skills') or [] if ok(x.get('name') or '')]
        profile['education'] = [x for x in profile.get('education') or [] if ok(edu_label(x))]
        for k in ('headlines', 'competencies'):
            profile[k] = [x for x in profile.get(k) or [] if ok(x.get('text') or '')]
        profile['answers'] = [x for x in profile.get('answers') or [] if ok(x.get('text') or '')]
        profile['roles'] = [dict(r, bullets=[b for b in r.get('bullets') or [] if ok(b.get('text') or '')]) for r in profile.get('roles') or []]
        profile['projects'] = [dict(r, bullets=[b for b in r.get('bullets') or [] if ok(b.get('text') or '')]) for r in profile.get('projects') or []]
    lines = []
    for r in profile.get('roles') or []:
        when = '%s to %s' % (r.get('start') or '?', r.get('end') or 'present')
        lines.append('[%s] ROLE: %s, %s (%s)' % (r['id'], r.get('title') or '', r.get('company') or '', when))
        for b in r.get('bullets') or []:
            lines.append('  [%s] BULLET: %s' % (b['id'], b.get('text') or ''))
    # answers are evidence, never resume copy: they are not offered to the model (core/answer_bullets.py)
    for s in profile.get('skills') or []:
        lines.append('[%s] SKILL: %s' % (s['id'], s.get('name') or ''))
    for e in profile.get('education') or []:
        lines.append('[%s] EDUCATION: %s, %s' % (e['id'], e.get('degree') or '', e.get('school') or ''))
    for s in profile.get('stories') or []:
        lines.append('[%s] STORY: %s. %s' % (s['id'], s.get('title') or '', s.get('text') or ''))
    for h in profile.get('headlines') or []:
        lines.append('[%s] HEADLINE: %s' % (h['id'], h.get('text') or ''))
    for c in profile.get('competencies') or []:
        lines.append('[%s] COMPETENCY: %s' % (c['id'], c.get('text') or ''))
    for pr in profile.get('projects') or []:
        lines.append('[%s] PROJECT: %s' % (pr['id'], pr.get('name') or ''))
        for b in pr.get('bullets') or []:
            lines.append('  [%s] PROJECT BULLET: %s' % (b['id'], b.get('text') or ''))
    return '\n'.join(lines)


def build_prompt(profile, posting):
    p = match.posting_dict(posting)
    head = '%s at %s' % (p['title'], p['company']) if p['company'] else p['title']
    text = (head + '\n\n' + p['description'])[:MAX_POSTING_CHARS]
    tpl = string.Template(PROMPT_PATH.read_text('utf-8'))
    return tpl.substitute(POSTING=text, ITEMS=_items_text(profile))


# ---- defensive parse -------------------------------------------------------

_KEYS = ('summary', 'bullets', 'cover', 'skills', 'education', 'headline')


def parse_reply(text):
    """Find the JSON object in a model reply (it may sit in prose or a code fence). Raises TailorError."""
    dec = json.JSONDecoder()
    s = text or ''
    for m in re.finditer(r'\{', s):
        try:
            obj, _end = dec.raw_decode(s[m.start():])
        except ValueError:
            continue
        if isinstance(obj, dict) and any(k in obj for k in _KEYS):
            return obj
    raise TailorError('The provider did not return a usable draft (no JSON object with bullets and a cover note '
                      'was found). Try again.')


def _cites(v):
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        if isinstance(x, str) and x.strip() and x.strip() not in out:
            out.append(x.strip())
    return out


def _line(v):
    """(text, cites) from a model line, which may be a dict or a bare string."""
    if isinstance(v, dict):
        t = v.get('text')
        return (t.strip() if isinstance(t, str) else ''), _cites(v.get('cites'))
    if isinstance(v, str):
        return v.strip(), []
    return '', []


# ---- fact check ------------------------------------------------------------

_SKIP_VOCAB = {'go', 'rest', 'react'}


def _vocab(profile):
    terms = {t for t in match.GENERIC_VOCAB if t not in _SKIP_VOCAB}
    for s in profile.get('skills') or []:
        if s.get('name'):
            terms.add(s['name'].strip().lower())
    for t in (profile.get('preferences') or {}).get('languages') or []:
        if isinstance(t, str) and t.strip():
            terms.add(t.strip().lower())
    return {t for t in terms if len(t) >= 2}


def _has_term(text, term):
    return re.search(r'(?<![\w+#.])' + re.escape(term) + r'(?![\w+#])', text, re.I) is not None


def check_line(text, cites, profile, idx, vocab, posting, evidence_ok=False):
    """Return a reason string if the line must be rejected, else ''. A line that will print may not cite an answer
    (answers are evidence only); evidence_ok is for words that never print (an answer itself, a practice story)."""
    if not text:
        return 'the line is empty'
    if not cites:
        return 'it cites no profile item'
    missing = [c for c in cites if c not in idx]
    if missing:
        return 'it cites an id that is not in the profile: %s' % ', '.join(missing)
    if not evidence_ok and any(idx[c]['kind'] == 'answer' or idx[c].get('evidence') for c in cites):
        return EVIDENCE_REASON
    cited = ' \n'.join(idx[c]['text'] for c in cites)
    allowed = [cited, posting.get('company', ''), posting.get('title', '')]
    problems = fact_guard.check_lines([text], fact_guard.Sources(allowed))
    if problems:
        kind, tok, _ctx = problems[0]
        return 'it brings in a %s not found in the cited items: %s' % (kind, tok)
    for term in sorted(vocab):
        if _has_term(text, term) and not _has_term(cited, term):
            return 'it names a skill not found in the cited items: %s' % term
    pco = (posting.get('company') or '').strip().lower()
    for r in profile.get('roles') or []:
        co = (r.get('company') or '').strip()
        if co and co.lower() != pco and _has_term(text, co) and not _has_term(cited, co):
            return 'it names an employer not found in the cited items: %s' % co
    return ''


# ---- build the draft -------------------------------------------------------

_STOPS = set(match.STOP)


def _stem_words(text):
    return {w[:6] for w in re.findall(r'[a-z][a-z+#.]{3,}', (text or '').lower()) if w not in _STOPS}


def ask_stems(posting_text, limit=150):
    counts = {}
    for w in re.findall(r'[a-z][a-z+#.]{3,}', (posting_text or '').lower()):
        if w not in _STOPS:
            counts[w[:6]] = counts.get(w[:6], 0) + 1
    return [k for k, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]]


def _same_text(text):
    """A bullet's words, for spotting the same line under two roles: case, marks and spacing do not count."""
    return ' '.join(re.findall(r'[a-z0-9%$]+', (text or '').lower()))


def _newness(role):
    """Sort key, larger for a newer role: its end (an open end with a start is the present), then its start. A role
    with no dates at all counts as the oldest."""
    def num(v):
        ds = [int(x) for x in re.findall(r'\d+', str(v or ''))]
        return (ds[0], ds[1] if len(ds) > 1 else 0) if ds else None
    start, end = num(role.get('start')), num(role.get('end'))
    if start is None and end is None:
        return ((0, 0), (0, 0))
    return (end or (9999, 12), start or (0, 0))


def dedupe_bullets(draft, profile):
    """The draft with each line under one role only: when the same bullet sits under two roles (two files of a
    knowledge base, or a line the person copied), the copy on the newer role stays and the other is taken off.
    Returns the draft itself when nothing repeats, else a copy."""
    roles = {r['id']: r for r in profile.get('roles') or []}
    owner = {}
    for dr in draft.roles:
        age = _newness(roles.get(dr['role_id']) or {})
        for b in dr['bullets']:
            k = _same_text(b.get('text'))
            if k and (k not in owner or age > owner[k][0]):
                owner[k] = (age, dr['role_id'])
    keep_all, kept = True, []
    for dr in draft.roles:
        seen, keep = set(), []
        for b in dr['bullets']:
            k = _same_text(b.get('text'))
            if k and (owner[k][1] != dr['role_id'] or k in seen):
                keep_all = False
                continue
            seen.add(k)
            keep.append(b)
        kept.append(keep)
    if keep_all:
        return draft
    out = Draft.from_dict(draft.to_dict())
    for dr, keep in zip(out.roles, kept):
        dr['bullets'] = copy.deepcopy(keep)
    return out


def build_draft(profile, posting, reply):
    """Fact-check a parsed reply (dict) into a Draft. Pure: no provider, no files."""
    p = match.posting_dict(posting)
    idx = _item_index(profile)
    vocab = _vocab(profile)
    d = Draft(posting_id=p['posting_id'], ask=ask_stems(p['title'] + ' ' + p['description']))
    rejected = d.rejected

    deny = fact_guard.deny_list(profile)

    def verdict(section, text, cites):
        why = check_line(text, cites, profile, idx, vocab, p)
        hit = fact_guard.deny_match(text, deny)
        if hit:
            why = 'it matches a phrase you said is not true of you: %s' % hit
        if why:
            rejected.append({'section': section, 'text': text or '(empty)', 'reason': why})
        return not why

    s = reply.get('summary')
    if s not in (None, '', {}):
        t, c = _line(s)
        if verdict('summary', t, c):
            d.summary = {'text': t, 'cites': c}

    by_role = {r['id']: [] for r in profile.get('roles') or []}
    covered = set()
    for b in reply.get('bullets') if isinstance(reply.get('bullets'), list) else []:
        t, c = _line(b)
        if not verdict('resume', t, c):
            continue
        anchor = next((x for x in c if idx[x]['kind'] in ('bullet', 'answer') and idx[x]['role']), None) or next(
            (x for x in c if idx[x]['kind'] == 'role'), None)
        if not anchor:
            rejected.append({'section': 'resume', 'text': t,
                             'reason': 'it cites no experience bullet or role, so it has no place in the resume'})
            continue
        by_role[idx[anchor]['role']].append({'text': t, 'cites': c, 'flagship': idx[anchor]['flagship']})
        covered.update(x for x in c if idx[x]['kind'] in ('bullet', 'answer'))
    for r in profile.get('roles') or []:
        # a flagship bullet always leads: any the reply left out is added as written in the profile
        pos = 0
        for b in r.get('bullets') or []:
            if b.get('flagship') and b['id'] not in covered and not fact_guard.deny_match(b.get('text') or '', deny):
                pos += 1
                by_role[r['id']].insert(pos - 1, {'text': b.get('text') or '', 'cites': [b['id']], 'flagship': True})
        if not by_role[r['id']]:
            # never a bare heading: a role the reply left empty gets one of its own profile bullets, as written
            # and cited; a role with no bullets in the profile is left out of the draft
            own = [b for b in r.get('bullets') or [] if (b.get('text') or '').strip() and not fact_guard.deny_match(b['text'], deny)]
            if not own:
                continue
            b = ([x for x in own if x.get('flagship')] or own)[0]
            by_role[r['id']].append({'text': b['text'], 'cites': [b['id']], 'flagship': bool(b.get('flagship'))})
        d.roles.append({'role_id': r['id'], 'bullets': by_role[r['id']]})

    # the line under the name: one of the person's own headlines, by id. Never new wording, never the posting's title.
    heads = [h for h in profile.get('headlines') or [] if (h.get('text') or '').strip() and not fact_guard.deny_match(h['text'], deny)]
    want = reply.get('headline')
    want = want.get('id') if isinstance(want, dict) else want
    if want not in (None, '', []):
        pick = next((h for h in heads if h['id'] == want), None)
        if pick is None:
            rejected.append({'section': 'headline', 'text': str(want), 'reason': 'it is not a usable headline id in the profile'})
    else:
        pick = None
    if pick is None and heads:
        ask = set(d.ask)
        pick = max(heads, key=lambda h: (len(_stem_words(h['text']) & ask), -heads.index(h)))
    if pick is not None:
        d.headline = {'id': pick['id'], 'text': pick['text'].strip(), 'cites': [pick['id']]}

    labels = {s['id']: s.get('name') or '' for s in profile.get('skills') or []}
    labels.update({e['id']: edu_label(e) for e in profile.get('education') or []})
    for key, kind, out in (('skills', 'skill', d.skills), ('education', 'education', d.education)):
        v = reply.get(key)
        for sid in v if isinstance(v, list) else []:
            if isinstance(sid, str) and sid in idx and idx[sid]['kind'] == kind:
                # a skill or an education entry is deny-checked by the words the resume would show
                hit = fact_guard.deny_match(labels.get(sid, ''), deny)
                if hit:
                    rejected.append({'section': key, 'text': labels.get(sid, sid),
                                     'reason': 'it matches a phrase you said is not true of you: %s' % hit})
                elif sid not in out:
                    out.append(sid)
            else:
                rejected.append({'section': key, 'text': str(sid),
                                 'reason': 'it is not a %s id in the profile' % kind})

    cov = reply.get('cover')
    for para in cov if isinstance(cov, list) else []:
        lines = para if isinstance(para, list) else (para.get('sentences') if isinstance(para, dict)
                                                     and isinstance(para.get('sentences'), list) else [para])
        kept = []
        for ln in lines:
            t, c = _line(ln)
            if verdict('cover', t, c):
                kept.append({'text': t, 'cites': c})
        if kept:
            cites = []
            for k in kept:
                cites.extend(x for x in k['cites'] if x not in cites)
            d.cover.append({'text': ' '.join(k['text'] for k in kept), 'cites': cites, 'sentences': kept})
    return dedupe_bullets(d, profile)


def tailor(profile, posting, provider):
    """Ask the provider for a draft and fact-check every line. Raises TailorError (plain sentence) on failure."""
    prompt = build_prompt(profile, posting)
    try:
        comp = provider.complete(prompt)
    except ProviderOff:
        raise TailorError('No provider is set, so nothing can be drafted. Set one first.')
    except ProviderError as e:
        raise TailorError('The provider failed: %s' % e)
    if getattr(comp, 'truncated', False):
        raise TailorError('The provider reply was cut off before it finished. Try again.')
    return build_draft(profile, posting, parse_reply(getattr(comp, 'text', '')))


# ---- page budget and trim --------------------------------------------------

def _wrap(text, width=None):
    return max(1, -(-len(text or '') // (width or BULLET_CHARS)))


def _budget(template):
    """(lines per page, characters per line) of the estimate for a layout."""
    return (CLASSIC_LINES_PER_PAGE, CLASSIC_CHARS) if template == 'classic' else (LINES_PER_PAGE, BULLET_CHARS)


def line_count(draft, profile=None, template=None):
    """Main-column lines the draft would take: header, summary, each role (3 lines), bullets, education.
    With the profile, the sections that travel with every draft are counted too (competencies, projects, skills),
    so the estimate is never optimistic for the one-column layout, which puts them all in the main column."""
    w = _budget(template)[1]

    def _wrap(text):
        return max(1, -(-len(text or '') // w))
    n = HEADER_LINES
    if draft.summary.get('text'):
        n += 2 + _wrap(draft.summary['text'])
    n += 2
    for r in draft.roles:
        n += 3 + sum(_wrap(b['text']) for b in r['bullets'])
    if draft.education:
        n += 2 + 2 * len(draft.education)
    if profile:
        comp = [c.get('text') or '' for c in profile.get('competencies') or [] if (c.get('text') or '').strip()]
        if comp:
            n += 2 + _wrap(' | '.join(comp))
        shown = shown_projects(draft, profile)
        for pr in shown:
            bl = [b.get('text') or '' for b in pr.get('bullets') or [] if (b.get('text') or '').strip()]
            if bl:
                n += 2 + sum(_wrap(t) for t in bl)
        if any(pr.get('bullets') for pr in shown):
            n += 2
        names = {s['id']: s for s in profile.get('skills') or []}
        cats = {}
        for sid in draft.skills:
            if sid in names:
                cats.setdefault(names[sid].get('category') or '', []).append(names[sid].get('name') or '')
        if cats:
            n += 2 + sum(_wrap('%s: %s' % (c, ', '.join(v))) for c, v in cats.items())
    return n


def shown_projects(draft, profile):
    """The profile's projects as this draft shows them: without the bullets trim() took off; a project left with
    no bullet is not shown."""
    cut = set(getattr(draft, 'projects_cut', None) or [])
    # one product printed as a role and as a project: the role stays, the project is not shown
    employers = {_same_text(r.get('company')) for r in profile.get('roles') or [] if _same_text(r.get('company'))}
    out = []
    for pr in profile.get('projects') or []:
        if _same_text(pr.get('name')) in employers:
            continue
        bl = [b for b in pr.get('bullets') or [] if b.get('id') not in cut and not is_answer_line(b)]
        if bl or not [b for b in pr.get('bullets') or [] if not is_answer_line(b)]:
            out.append(dict(pr, bullets=bl))
    return out


def fits(draft, max_pages=2, profile=None, template=None):
    """The estimate, used only when the rendered page count cannot be measured (no browser on this computer).
    Without a profile and a template it is the older, narrower two-column estimate."""
    return line_count(draft, profile, template) <= max_pages * _budget(template)[0]


# ---- fill: depth from the knowledge base -----------------------------------

def user_answers(profile, role_id=None):
    """Answers the person wrote to fit questions (source "you"), with text; only those of one job when given."""
    return [a for a in profile.get('answers') or [] if profile_mod.own_answer(a) and (a.get('text') or '').strip()
            and (role_id is None or a.get('role') == role_id)]


def sync_answer(draft, aid, new_text=None):
    """A copy of the draft after the answer `aid` was edited (new_text) or deleted (None). A resume line that is
    the answer alone takes the new words; any other line that cites it is removed, since what it rested on changed.
    Every removal is named in `trimmed`. Returns (draft, changed)."""
    d = Draft.from_dict(draft.to_dict())
    changed = False
    why = 'its answer was deleted' if new_text is None else 'its answer was edited'
    for r in d.roles:
        keep = []
        for b in r['bullets']:
            if aid not in (b.get('cites') or []):
                keep.append(b)
            elif new_text is not None and b['cites'] == [aid]:
                if b['text'] != new_text:
                    b['text'], changed = new_text, True
                keep.append(b)
            else:
                d.trimmed.append({'text': b['text'], 'reason': why})
                changed = True
        r['bullets'] = keep
    if aid in (d.summary.get('cites') or []):
        d.trimmed.append({'text': d.summary.get('text') or '', 'reason': why})
        d.summary, changed = {'text': '', 'cites': []}, True
    paras = []
    for c in d.cover:
        sents = [x for x in c.get('sentences') or [{'text': c.get('text') or '', 'cites': c.get('cites') or []}]]
        kept = [x for x in sents if aid not in (x.get('cites') or [])]
        if len(kept) != len(sents):
            changed = True
            d.trimmed.extend({'text': x['text'], 'reason': why} for x in sents if x not in kept)
            if not kept:
                continue
            cites = []
            for x in kept:
                cites.extend(i for i in x['cites'] if i not in cites)
            c = {'text': ' '.join(x['text'] for x in kept), 'cites': cites, 'sentences': kept}
        paras.append(c)
    d.cover = paras
    d.added = [x for x in d.added if new_text is not None or aid not in (x.get('cites') or [])]
    for x in d.added:
        if new_text is not None and x.get('cites') == [aid]:
            x['text'] = new_text
    return d, changed


def all_drafts():
    """(posting id, Draft) for every saved draft that can be read."""
    out = []
    d = paths.drafts_dir()
    for f in sorted(d.glob('*.json')) if d.is_dir() else []:
        try:
            dr = Draft.from_dict(json.loads(f.read_text('utf-8')))
        except (OSError, ValueError, TailorError):
            continue
        out.append((dr.posting_id or f.stem, dr))
    return out

FILL_REASON = 'added from your profile as written: the page had room'


def fill_candidates(draft, profile):
    """What fill() may add, in the order it adds it: [(kind, role_id or None, item)].
    Only the person's own items, unchanged: skills and education the draft left out, then role bullets that no
    draft line cites. Bullets go round by round, so recent roles get depth first: a bullet's turn is the number of
    bullets its role would then hold, plus half a turn for each role above it; within a role the bullets the posting
    asks for and those with a number (an outcome) come first. Lines matching the deny list are never candidates:
    for education that is its "degree, school" label, the words the resume would show."""
    deny = fact_guard.deny_list(profile)
    ask = set(draft.ask)
    out = []
    for s in profile.get('skills') or []:
        if s['id'] not in draft.skills and (s.get('name') or '').strip() and not fact_guard.deny_match(s['name'], deny):
            out.append(('skill', None, s))
    for e in profile.get('education') or []:
        label = edu_label(e)
        if e['id'] not in draft.education and label.strip() and not fact_guard.deny_match(label, deny):
            out.append(('education', None, e))
    cited = {c for r in draft.roles for b in r['bullets'] for c in b.get('cites') or []}
    have = {r['role_id']: len(r['bullets']) for r in draft.roles}
    # a line already on the page, or one a newer role also holds, is never added again under another role
    shown = {_same_text(b.get('text')) for r in draft.roles for b in r['bullets']}
    newest = {}
    for r in profile.get('roles') or []:
        for b in r.get('bullets') or []:
            k = _same_text(b.get('text'))
            if k and (k not in newest or _newness(r) > newest[k][0]):
                newest[k] = (_newness(r), r['id'])
    ranked = []
    for i, r in enumerate(profile.get('roles') or []):
        # a confirmed answer-bullet is an ordinary bullet here; an answer itself is never a candidate
        free = [b for b in list(r.get('bullets') or []) if b['id'] not in cited and (b.get('text') or '').strip()
                and not fact_guard.deny_match(b['text'], deny) and _same_text(b['text']) not in shown
                and newest.get(_same_text(b['text']), (None, r['id']))[1] == r['id']]
        def strength(b):
            t = b.get('text') or ''
            weak = 1 if (_GENERIC.match(t) and not re.search(r'\d', t)) else 0
            return (weak, -_strength({'text': t}, ask))
        free.sort(key=lambda b: (not b.get('flagship'), strength(b)))   # sort is stable: profile order breaks ties
        for k, b in enumerate(free):
            ranked.append(((have.get(r['id'], 0) + k) + 0.5 * i, i, k, r['id'], b))
    ranked.sort(key=lambda x: x[:3])
    out += [('bullet', x[3], x[4]) for x in ranked]
    idx, vocab = _item_index(profile), _vocab(profile)
    checked = []
    for kind, rid, item in out:
        text = edu_label(item) if kind == 'education' else item['name' if kind == 'skill' else 'text']
        if not check_line(text, [item['id']], profile, idx, vocab, {}):
            checked.append((kind, rid, item))
    return checked


def _with(draft, profile, cands):
    """A copy of the draft with the first candidates added, each named in `added`."""
    d = Draft.from_dict(draft.to_dict())
    order = [r['id'] for r in profile.get('roles') or []]
    for kind, rid, item in cands:
        if kind == 'project':
            d.projects_cut.remove(item['id'])
            d.added.append({'text': item['text'], 'cites': [item['id']], 'kind': kind, 'reason': FILL_REASON})
        elif kind == 'skill':
            d.skills.append(item['id'])
            d.added.append({'text': item.get('name') or '', 'cites': [item['id']], 'kind': 'skill', 'reason': FILL_REASON})
        elif kind == 'education':
            d.education.append(item['id'])
            label = ', '.join(x for x in (item.get('degree'), item.get('school')) if x)
            d.added.append({'text': label, 'cites': [item['id']], 'kind': 'education', 'reason': FILL_REASON})
        else:
            role = next((r for r in d.roles if r['role_id'] == rid), None)
            if role is None:   # keep the roles in profile order
                role = {'role_id': rid, 'bullets': []}
                at = sum(1 for r in d.roles if r['role_id'] in order and order.index(r['role_id']) < order.index(rid))
                d.roles.insert(at, role)
            role['bullets'].append({'text': item['text'], 'cites': [item['id']], 'flagship': bool(item.get('flagship'))})
            d.added.append({'text': item['text'], 'cites': [item['id']], 'kind': 'bullet', 'reason': FILL_REASON})
    return d


def restore_merges(draft, profile):
    """Expand merged lines only where the role would fall below its visible floor."""
    sources = {r['id']: r for r in profile.get('roles') or []}
    deny = fact_guard.deny_list(profile)
    idx = None
    result = draft
    for i, role in enumerate(draft.roles):
        src = sources.get(role['role_id'], {})
        items = {b['id']: b for b in src.get('bullets') or []}
        floor = min(ROLE_FLOOR, len(items))
        bullets = role['bullets']
        if not any(len(b.get('cites', [])) > 1 for b in bullets):
            continue
        title = (src.get('title') or '').strip().lower()

        def visible(text):
            return text.strip() and text.strip().lower() != title and not fact_guard.deny_match(text, deny)

        count = sum(1 for b in bullets if visible(b['text']))
        if count >= floor:
            continue
        seen = {b['cites'][0] for b in bullets if len(b['cites']) == 1 and visible(b['text'])}
        expanded = []
        for b in bullets:
            ids = [c for c in dict.fromkeys(b['cites']) if c in items]
            if count >= floor or len(ids) < 2:
                expanded.append(b)
                continue
            if idx is None:
                idx, vocab = _item_index(profile), _vocab(profile)
            count -= int(bool(visible(b['text'])))
            for c in ids:
                text = items[c].get('text') or ''
                if c in seen or not visible(text) or check_line(text, [c], profile, idx, vocab, {}):
                    continue
                expanded.append(dict(text=text, cites=[c], flagship=bool(items[c].get('flagship'))))
                seen.add(c)
                count += 1
        if expanded == bullets:
            continue
        if result is draft:
            result = Draft.from_dict(draft.to_dict())
        result.roles[i]['bullets'] = expanded
        if count < floor:
            # A saved merge may cite only part of the role. Use the same checked
            # candidates as fill when exporting it without a fresh tailor pass.
            spare = [c for c in fill_candidates(result, profile)
                     if c[0] == 'bullet' and c[1] == role['role_id'] and visible(c[2]['text'])]
            result = _with(result, profile, spare[:floor - count])
    return result


def fill_to_target(draft, profile, max_pages, pages, template='classic'):
    """Fit first, then find the shortest ranked prefix reaching 85% of the final page."""
    draft = restore_merges(draft, profile)
    original_added = len(draft.added)
    # Reserve each role's checked minimum before measuring optional depth.
    have = {r['role_id']: len(r['bullets']) for r in draft.roles}
    floor = []
    for candidate in fill_candidates(draft, profile):
        kind, rid, _ = candidate
        if kind == 'bullet' and have.get(rid, 0) < ROLE_FLOOR:
            floor.append(candidate)
            have[rid] = have.get(rid, 0) + 1
    if floor:
        draft = _with(draft, profile, floor)
    fitted = trim_to_pages(draft, max_pages, pages=pages, profile=profile, template=template)
    candidates = fill_candidates(fitted, profile)
    if fitted.projects_cut:
        idx, vocab, deny = _item_index(profile), _vocab(profile), fact_guard.deny_list(profile)
        for project in profile.get('projects') or []:
            for bullet in project.get('bullets') or []:
                text = bullet.get('text') or ''
                if (bullet['id'] in fitted.projects_cut and not is_answer_line(bullet) and not fact_guard.deny_match(text, deny)
                        and not check_line(text, [bullet['id']], profile, idx, vocab, {})):
                    candidates.append(('project', None, bullet))
    roles = sorted(profile.get('roles') or [], key=lambda r: (not r.get('end'), r.get('start') or ''), reverse=True)
    order = {r['id']: i for i, r in enumerate(roles)}
    cut = {item['text'] for item in fitted.trimmed}
    # Stable sort preserves the existing flagship and relevance order within a role.
    candidates.sort(key=lambda c: (c[2].get('text', c[2].get('name')) not in cut,
                                   order.get(c[1], len(order))))

    def finish(result, n, stop):
        # Report additions in profile order, including the reserved bullets.
        added = result.added[original_added:]
        owners = {item['id']: rid for _, rid, item in floor + candidates}
        if added:
            result.added[original_added:] = sorted(added, key=lambda a: order.get(owners.get(a['cites'][0]), len(order)))
        return _fill_stats(result, floor + candidates, len(floor) + n, stop, how, max_pages, note)

    how = 'pdf'
    note = None
    measured_prefixes = {}

    def measure(n):
        nonlocal how, note
        if n in measured_prefixes:
            return measured_prefixes[n]
        trial = _with(fitted, profile, candidates[:n])
        try:
            count = pages(trial)
            if getattr(count, 'estimated', False):
                how = 'estimate'
                note = note or 'no_browser'
            measured_prefixes[n] = count, getattr(count, 'fill', None)
        except MeasureError:
            how = 'estimate'
            note = 'browser_failed'   # a browser was there and could not print: never a silent fallback
            lines = line_count(trial, profile, template)
            budget = _budget(template)[0]
            measured_prefixes[n] = 1 + (lines - 1) // budget, ((lines - 1) % budget + 1) / budget
        return measured_prefixes[n]

    count, fraction = measure(0)
    if count > max_pages:
        return finish(fitted, 0, 'over_limit_before_fill')
    if count == max_pages and fraction is not None and fraction >= .85:
        return finish(fitted, 0, 'target' if candidates else 'all_used')
    lo, hi = 0, len(candidates)
    while lo < hi:
        mid = (lo + hi) // 2
        count, fraction = measure(mid)
        if count > max_pages or (count == max_pages and fraction is not None and fraction >= .85):
            hi = mid
        else:
            lo = mid + 1
    count, fraction = measure(lo)
    if count > max_pages and lo:
        lo -= 1
    result = _with(fitted, profile, candidates[:lo])
    restored = {item['text'] for item in result.added[len(fitted.added):]}
    result.trimmed = [item for item in result.trimmed if item['text'] not in restored]
    stop = 'all_used' if lo == len(candidates) else 'target' if count <= max_pages else 'page_cap'
    return finish(result, lo, stop)


def fill(draft, profile, max_pages=2, pages=None, template=None):
    """Return a copy of the draft with as much of the person's own knowledge base added as fits max_pages.

    A model reply is often short (it is asked to leave out what does not help), and a role it leaves out gets a
    single bullet back, so drafts came out at about one page even for a long career. This step adds, in
    fill_candidates() order and word for word, the most items for which the rendered page count stays within
    max_pages. Nothing is reworded and nothing new is said: every added line is one profile item, cited by its own
    id. `pages` (see measured()) measures the rendered PDF; without it, or when no browser can measure, the line
    estimate with the profile decides. When the floor does not fit, the draft is cut by trim_to_pages(), the shared order."""
    draft = restore_merges(draft, profile)
    cands = fill_candidates(draft, profile)
    # first each role is brought to ROLE_FLOOR bullets (or all it has): when that does not fit, trim() takes
    # projects and skills off before any role bullet, so the floor is never paid for with a role's depth
    need = {r['role_id']: max(0, ROLE_FLOOR - len(r['bullets'])) for r in draft.roles}
    floor = []
    for c in cands:
        if c[0] == 'bullet' and need.get(c[1], 0) > 0:
            floor.append(c)
            need[c[1]] -= 1
    cands = floor + [c for c in cands if not any(c is f for f in floor)]
    nf = len(floor)
    base = _with(draft, profile, floor) if floor else Draft.from_dict(draft.to_dict())
    if len(cands) == nf:
        return _fill_stats(base, cands, nf, 'all_used', None, max_pages)

    def est(d):
        return 1 if fits(d, max_pages, profile, template) else max_pages + 1
    note = None
    for how, count in ((('pdf', pages), ('estimate', est)) if pages is not None else (('estimate', est),)):
        if how == 'estimate' and pages is not None:
            note = 'browser_failed'
        try:
            if count(base) > max_pages:   # the shared order pays for the floor: projects and skills first
                cut = trim_to_pages(base, max_pages, pages=pages if how == 'pdf' else None, profile=profile, template=template)
                return _fill_stats(cut, cands, nf, 'over_limit_before_fill', how, max_pages, note)
            if count(_with(draft, profile, cands)) <= max_pages:
                return _fill_stats(_with(draft, profile, cands), cands, len(cands), 'all_used', how, max_pages, note)
            lo, hi = nf, len(cands) - 1         # the most candidates that still fit: lo fits, hi + 1 does not
            while lo < hi:
                k = (lo + hi + 1) // 2
                if count(_with(draft, profile, cands[:k])) <= max_pages:
                    lo = k
                else:
                    hi = k - 1
            return _fill_stats(_with(draft, profile, cands[:lo]), cands, lo, 'page_cap', how, max_pages, note)
        except MeasureError:
            continue
    return _fill_stats(base, cands, nf, 'not_measured', None, max_pages, note)


FILL_STOPS = ('target', 'all_used', 'page_cap', 'over_limit_before_fill', 'not_measured')


def _fill_stats(d, cands, n, stop, how, max_pages, note=None):
    """Record on the draft what fill() had and what it placed: counts by kind and why it stopped, never line text.
    stop is target (85% reached), all_used (every candidate placed, or there were none), page_cap (the next candidate would pass
    max_pages), over_limit_before_fill (the draft was already over, left for trim) or not_measured (no count
    could be made). `measure` is pdf, estimate or None. `measure_note` says why a page measure fell back to the
    estimate: browser_failed (a browser was asked and could not print) or no_browser (none is installed); None
    when the PDF measured it or the estimate was the only measure asked for. The pick shows a notice for it."""
    def by_kind(xs):
        out = {'skill': 0, 'education': 0, 'bullet': 0}
        for kind, _rid, _item in xs:
            out[kind] = out.get(kind, 0) + 1
        return out
    d.fill_stats = {'available': len(cands), 'added': n, 'available_by_kind': by_kind(cands),
                    'added_by_kind': by_kind(cands[:n]), 'stop': stop, 'measure': how,
                    'measure_note': note if how == 'estimate' else None, 'max_pages': max_pages}
    return d


_GENERIC = re.compile(r'^\s*(?:coached|supported|helped|assisted|collaborated|participated|worked with|'
                      r'responsible for|involved in|contributed to|improved (?:collaboration|communication))\b', re.I)


def _norm_words(text):
    return {w for w in re.findall(r'[a-z]{4,}', (text or '').lower()) if w not in _STOPS}


def _strength(b, ask):
    s = len(_stem_words(b['text']) & set(ask))
    return s + (2 if re.search(r'\d', b['text']) else 0)


def trim_to_pages(draft, max_pages=2, pages=None, profile=None, template=None, hard=False):
    """THE trim order, shared by tailor, fill and export (also importable as core.fit.trim_to_pages): return a copy
    of the draft cut to fit max_pages by the fixed order of _trim(), stopping as soon as it fits. Projects and
    skills go first, then role bullets with the oldest roles cut first. When the floor itself exceeds
    the budget, the second pass protects the two newest roles.

    `pages` is a function draft -> the number of pages the draft really takes when rendered (see measured()).
    With it, the fit is measured, never estimated: the fewest cuts of the fixed order that bring the rendered
    page count to max_pages are applied. Without it, or when it fails (no browser), the line estimate is used.
    The cut order and the naming of every cut are the same either way. hard (export only) adds the cuts that
    always end within max_pages; see _trim()."""
    n0 = len(draft.trimmed)
    if pages is not None:
        try:
            if pages(draft) <= max_pages:
                return Draft.from_dict(draft.to_dict())
            total = len(_trim(draft, max_pages, lambda d: False, profile, hard).trimmed) - n0
            lo, hi, best = 1, total, None
            while lo <= hi:
                k = (lo + hi) // 2
                cand = _trim(draft, max_pages, lambda d, k=k: len(d.trimmed) - n0 >= k, profile, hard)
                if pages(cand) <= max_pages:
                    best, hi = cand, k - 1
                else:
                    lo = k + 1
            if best is not None:
                return best
            return _trim(draft, max_pages, lambda d: False, profile, hard)   # every cut made and still too long: the notice says so
        except MeasureError:
            pass
    return _trim(draft, max_pages, lambda d: fits(d, max_pages, profile, template), profile, hard)


trim = trim_to_pages   # the older name, kept for callers and tests


class MeasureError(Exception):
    """The rendered page count could not be measured."""


class TooLong(Exception):
    """An export that cannot be brought within max_pages by the trim order; str(e) says so in one sentence."""


def whole_draft(profile, posting_text=''):
    """A Draft holding the whole profile as written: every role with all its bullets (each cited by its own id),
    every skill and education entry. The untailored export trims this when the profile is over the page limit."""
    d = Draft(ask=ask_stems(posting_text or ''))
    for r in profile.get('roles') or []:
        bl = [{'text': b['text'], 'cites': [b['id']], 'flagship': bool(b.get('flagship'))}
              for b in r.get('bullets') or [] if (b.get('text') or '').strip()]
        if bl:
            d.roles.append({'role_id': r['id'], 'bullets': bl})
    d.skills = [s_['id'] for s_ in profile.get('skills') or []]
    d.education = [e['id'] for e in profile.get('education') or []]
    return dedupe_bullets(d, profile)


def fit_export(draft, profile, max_pages, pages):
    """(draft, pages before, pages after): the draft cut by the trim order, measured with `pages`, until the
    rendered page count is within max_pages. When the usual order is not enough the export trims further (the hard
    cuts of _trim(): flagship bullets, older roles, the rest of the skills), so a draft the app built is never
    refused. Raises TooLong only when nothing is left to cut, and MeasureError when the pages cannot be counted.
    Measure after restoring any merged lines below the visible floor."""
    draft = restore_merges(draft, profile)
    before = pages(draft)
    if before <= max_pages:
        return draft, before, before
    cut = trim_to_pages(draft, max_pages, pages=pages, profile=profile)
    after = pages(cut)
    if after > max_pages:
        cut = trim_to_pages(draft, max_pages, pages=pages, profile=profile, hard=True)
        after = pages(cut)
    if after > max_pages:
        raise TooLong('This resume is %d pages and the limit is %d. Every cut the trim order allows still leaves %d '
                      'pages, so no file was made. Remove something by hand, then export again.' % (before, max_pages, after))
    return cut, before, after


def cut_one_more(draft, base, max_pages, profile):
    """base cut by the hard order with one cut more than `draft` (which was cut from base); None when no cut is
    left. For an export whose file came out longer than its measure."""
    n0 = len(base.trimmed)
    want = len(draft.trimmed) - n0 + 1
    nxt = _trim(base, max_pages, lambda d: len(d.trimmed) - n0 >= want, profile, True)
    return nxt if len(nxt.trimmed) - n0 >= want else None


def measured(profile, template=None, options=None):
    """A `pages` function for trim(): renders the draft and counts the pages of the PDF the browser makes."""
    from . import render_resume

    def pages(draft):
        try:
            return render_resume.measure_pages(render(draft, profile, template or render_resume.DEFAULT_TEMPLATE, options))
        except render_resume.RenderError as e:
            raise MeasureError(str(e))
    return pages


def _trim(draft, max_pages, fits, profile=None, hard=False):
    """The fixed cut order. `fits(draft)` says when to stop:
    P project bullets (the weakest, latest first; a project with none left is not shown), S skills the posting does
    not ask for, down to SKILL_FLOOR; then, in two passes, the role cuts: 0 repeated and generic bullets, 1 bullets
    the posting does not ask for, 2 the weakest bullet of each role, oldest role first by start date (current roles
    count as newest). Keep every role at ROLE_FLOOR while skills or surplus bullets remain.
    Bullets with flagship true are never cut, and a role
    is never removed or left bare. Every cut is named in `trimmed`. If it still does not fit, `notice` says so and
    nothing else is cut, unless `hard` (export only): then exhaust remaining skills and surplus flagship
    bullets before the emergency cuts to role depth and older roles. Before an older role leaves the page it drops
    to its compact one-line form (title, company, dates), then that role's bullets go (C1, C2): a role is never
    printed as a full heading with nothing under it."""
    d = Draft.from_dict(draft.to_dict())
    ask = set(d.ask)
    profile = profile or {}

    def cut(role, b, why):
        role['bullets'].remove(b)
        d.trimmed.append({'text': b['text'], 'reason': why})

    if fits(d):
        return d

    # Sort only the dated slots. Unknown dates stay in profile order and ties are stable.
    sources = {r['id']: r for r in profile.get('roles') or []}
    ranked = list(d.roles)
    dates = {}
    for i, role in enumerate(ranked):
        source = sources.get(role['role_id'], {})
        start = str(source.get('start') or '').strip()
        try:
            suffix = {4: '-01-01', 7: '-01'}.get(len(start), '')
            dates[i] = (not source.get('end'), datetime.date.fromisoformat(start + suffix))
        except ValueError:
            continue
    for slot, index in zip(dates, sorted(dates, key=dates.get, reverse=True)):
        ranked[slot] = d.roles[index]

    def all_bullets():
        return [(i, r, b) for i, r in enumerate(ranked) for b in r['bullets']]

    # P: projects travel with every draft; they go before any role bullet
    pb = [(j, k, pr, b) for j, pr in enumerate(profile.get('projects') or []) for k, b in enumerate(pr.get('bullets') or [])
          if b.get('id') and b['id'] not in d.projects_cut and (b.get('text') or '').strip()]
    for j, k, pr, b in sorted(pb, key=lambda x: (_strength({'text': x[3]['text']}, ask), -x[0], -x[1])):
        d.projects_cut.append(b['id'])
        d.trimmed.append({'text': b['text'], 'reason': 'project, cut before any role bullet', 'kind': 'project'})
        if fits(d):
            return d
    # S: skills the posting does not ask for, latest first, down to SKILL_FLOOR
    names = {x['id']: x.get('name') or '' for x in profile.get('skills') or []}

    def skill_cuts(floor, asked_too):
        for sid in reversed(list(d.skills)):
            if len(d.skills) <= floor:
                return False
            if not asked_too and _stem_words(names.get(sid, '')) & ask:
                continue
            d.skills.remove(sid)
            d.trimmed.append({'text': names.get(sid, sid), 'kind': 'skill', 'reason': 'skill the posting does not ask for'
                              if not (_stem_words(names.get(sid, '')) & ask) else 'skill, cut to fit the page'})
            if fits(d):
                return True
        return False
    if skill_cuts(SKILL_FLOOR, False):
        return d

    def role_pass(floor_of):
        # 0: repeats first, then generic duties; scan newest first to cut the older copy, or the later bullet within a role
        seen = []
        for i, r, b in all_bullets():
            words = _norm_words(b['text'])
            dup = next((w for w in seen if words and len(words & w) / len(words | w) >= 0.6), None)
            if dup is not None and not b.get('flagship') and len(r['bullets']) > floor_of(i):
                cut(r, b, 'repeats another bullet')
                if fits(d):
                    return True
            else:
                seen.append(words)
        gen = [(i, r, b) for i, r, b in all_bullets()
               if not b.get('flagship') and _GENERIC.match(b['text']) and not re.search(r'\d', b['text'])]
        # no step takes a role's last bullet: the role, and the title over it, stay on the page
        for i, r, b in sorted(gen, key=lambda x: (-x[0], _strength(x[2], ask))):
            if len(r['bullets']) <= floor_of(i):
                continue
            cut(r, b, 'states a duty without a result')
            if fits(d):
                return True
        # 1: bullets the posting does not ask for (no overlap), oldest then weakest first
        off = [(i, r, b) for i, r, b in all_bullets() if not b.get('flagship') and not (_stem_words(b['text']) & ask)]
        for i, r, b in sorted(off, key=lambda x: (-x[0], _strength(x[2], ask))):
            if len(r['bullets']) <= floor_of(i):
                continue
            cut(r, b, 'the posting does not ask for it')
            if fits(d):
                return True
        # 2: the weakest non-flagship bullet of each role, oldest roles first, repeated while any role keeps more
        progress = True
        while progress:
            progress = False
            for i in range(len(ranked) - 1, -1, -1):
                r = ranked[i]
                if len(r['bullets']) <= floor_of(i):
                    continue
                cand = [b for b in r['bullets'] if not b.get('flagship')]
                if not cand:
                    continue
                b = min(cand, key=lambda x: (_strength(x, ask), -r['bullets'].index(x)))
                cut(r, b, 'weakest bullet of an older role' if i else 'weakest bullet of the newest role')
                progress = True
                if fits(d):
                    return True
        return False
    if role_pass(lambda i: ROLE_FLOOR):
        return d
    if hard:
        notice = ('To fit %d pages the export cut further than the usual order: see each cut and its reason.' % max_pages)
        d.notice = notice
        if skill_cuts(0, False) or skill_cuts(0, True):
            return d
        for r in reversed(ranked):
            while len(r['bullets']) > ROLE_FLOOR:
                cut(r, r['bullets'][-1], 'cut to fit the page')
                if fits(d):
                    return d
    # Only fall below the floor when even the minimum content exceeds max_pages.
    if not sources or (not d.skills and all(len(r['bullets']) <= ROLE_FLOOR for r in ranked)):
        if role_pass(lambda i: ROLE_FLOOR if i < 2 else 1):
            return d
    if hard:
        for r in reversed(ranked):
            while len(r['bullets']) > 1:
                cut(r, r['bullets'][-1], 'cut to fit the page')
                if fits(d):
                    return d
        # C1, C2: before any role leaves the page, an older role (oldest first, the newest stays) drops to its
        # compact one-line form (title, company, dates), then that role's bullets go; the line stays
        for i in range(len(ranked) - 1, 0, -1):
            r = ranked[i]
            if not r.get('compact'):
                r['compact'] = True
                d.trimmed.append({'text': _role_label(r, sources), 'kind': 'role',
                                  'reason': 'older role shortened to one line: title, company, dates'})
                if fits(d):
                    return d
            if r['bullets']:
                while r['bullets']:
                    cut(r, r['bullets'][-1], 'older role kept as one line, without its bullets')
                if fits(d):
                    return d
        for i in range(len(ranked) - 1, 0, -1):           # H3: older roles, the newest stays
            r = ranked[i]
            while r['bullets']:
                cut(r, r['bullets'][-1], 'older role left off to fit the page')
            if r.pop('compact', None):
                d.trimmed.append({'text': _role_label(r, sources), 'kind': 'role', 'reason': 'older role left off to fit the page'})
            if fits(d):
                return d
    d.notice = ('The draft does not fit %d pages: what is left is flagship bullets, the last bullet of each role '
                'and the sections an ATS needs. Cut something by hand.' % max_pages)
    return d


def _role_label(role, sources):
    src = sources.get(role['role_id'], {})
    return ' at '.join(x for x in (src.get('title'), src.get('company')) if x) or role['role_id']


# ---- render ----------------------------------------------------------------

def draft_to_profile(draft, profile):
    """A profile-shaped dict holding only the draft's chosen items, ready for render_resume.render_html.
    Draft text replaces profile text; each bullet's data-item id is its first cited bullet id."""
    draft = without_evidence(draft, profile)   # an answer never prints by itself
    out = {'schema_version': profile.get('schema_version', 1), 'contact': copy.deepcopy(profile.get('contact') or {}),
           'summary': draft.summary.get('text') or profile.get('summary') or '', 'roles': [], 'skills': [], 'education': []}
    if profile.get('deny'):
        out['deny'] = list(profile['deny'])
    prefs = profile.get('preferences') or {}
    if isinstance(prefs.get('render'), dict):
        out['preferences'] = {'render': copy.deepcopy(prefs['render'])}
    profile = profile_mod.restore_titles(profile)
    roles = {r['id']: r for r in profile.get('roles') or []}
    used = set()
    # optional lists travel with the draft: the chosen headline alone, competencies and projects as written
    if draft.headline.get('id'):
        out['headlines'] = [copy.deepcopy(h) for h in profile.get('headlines') or [] if h.get('id') == draft.headline['id']]
    elif profile.get('headlines'):
        out['headlines'] = copy.deepcopy(profile['headlines'])
    if profile.get('competencies'):
        out['competencies'] = copy.deepcopy(profile['competencies'])
    if profile.get('projects'):
        out['projects'] = copy.deepcopy(shown_projects(draft, profile))   # without the project bullets trim() cut
    for dr in dedupe_bullets(draft, profile).roles:   # a line is printed under one role only: the newer one
        src = roles.get(dr['role_id'])
        if not src or not (dr['bullets'] or dr.get('compact')):
            continue   # a role with nothing under it is never rendered, unless trim kept it as one line
        role = {k: copy.deepcopy(v) for k, v in src.items() if k != 'bullets'}
        if dr.get('compact'):
            role['compact'] = True   # printed on one line: title, company, dates
        role['bullets'] = []
        for b in dr['bullets']:
            if (b.get('text') or '').strip().lower() == (role.get('title') or '').strip().lower():
                continue   # a role's title is its heading, never also a bullet (a draft made before the title came back)
            bid = next((c for c in b['cites'] if c.startswith(dr['role_id'] + '-') or
                        any(x.get('id') == c for x in src.get('bullets') or [])), None) or (b['cites'] or ['x'])[0]
            n, uniq = 1, bid
            while uniq in used:
                n += 1
                uniq = '%s~%d' % (bid, n)
            used.add(uniq)
            role['bullets'].append({'id': uniq, 'text': b['text'], 'flagship': bool(b.get('flagship'))})
        out['roles'].append(role)
    keep = set(draft.skills)
    out['skills'] = [copy.deepcopy(s) for s in profile.get('skills') or [] if s['id'] in keep]
    keep = set(draft.education)
    out['education'] = [copy.deepcopy(e) for e in profile.get('education') or [] if e['id'] in keep]
    return out


def report(draft, profile):
    """What a draft leaves off the page and what it words differently, so nothing is dropped silently:
    omitted   [{id, kind, label, reason}] profile items that are not on the tailored page
    reworded  [{id, text, original}] bullets whose wording is not, byte for byte, a profile bullet's
    left_out  entries with no content (render_resume.left_out), stripped: lines matching the deny list."""
    from . import render_resume
    used = {c for r in draft.roles for b in r['bullets'] for c in b['cites']}
    in_draft = {r['role_id'] for r in draft.roles if r['bullets'] or r.get('compact')}
    texts = {b['id']: b.get('text') or '' for r in profile.get('roles') or [] for b in r.get('bullets') or []}
    gone = {x['id'] for x in render_resume.left_out(profile)} | {x['id'] for x in render_resume.stripped(profile)}
    trimmed = {t['text']: t['reason'] for t in draft.trimmed}
    omitted = []
    for r in profile.get('roles') or []:
        label = ' at '.join(x for x in (r.get('title'), r.get('company')) if x)
        if r['id'] not in in_draft and r['id'] not in gone:
            omitted.append({'id': r['id'], 'kind': 'role', 'label': label, 'reason': 'no bullet of this role is in the draft'})
            continue
        for b in r.get('bullets') or []:
            if b['id'] not in used and b['id'] not in gone and r['id'] in in_draft:
                omitted.append({'id': b['id'], 'kind': 'bullet', 'label': (b.get('text') or '')[:120],
                                'reason': trimmed.get(b.get('text') or '', 'not chosen for this posting')})
    for s in profile.get('skills') or []:
        if s['id'] not in draft.skills and s['id'] not in gone:
            omitted.append({'id': s['id'], 'kind': 'skill', 'label': s.get('name') or '', 'reason': 'not chosen for this posting'})
    for e in profile.get('education') or []:
        if e['id'] not in draft.education and e['id'] not in gone:
            omitted.append({'id': e['id'], 'kind': 'education', 'label': ', '.join(x for x in (e.get('degree'), e.get('school')) if x),
                            'reason': 'not chosen for this posting'})
    reworded = []
    for r in draft.roles:
        for b in r['bullets']:
            if b['text'] not in texts.values():
                bid = next((c for c in b['cites'] if c in texts), '')
                reworded.append({'id': bid, 'text': b['text'], 'original': texts.get(bid, '')})
    return {'omitted': omitted, 'reworded': reworded, 'left_out': render_resume.left_out(profile),
            'stripped': render_resume.stripped(profile)}


def render(draft, profile, template=None, options=None):
    from . import render_resume
    template = template or render_resume.DEFAULT_TEMPLATE
    return render_resume.render_html(draft_to_profile(draft, profile), template, options)


# ---- save and load ---------------------------------------------------------

def _safe_name(posting_id):
    pid = str(posting_id or '')
    safe = re.sub(r'[^A-Za-z0-9._-]', '_', pid).strip('.') or 'posting'
    if safe != pid:
        safe = '%s-%s' % (safe[:80], hashlib.sha1(pid.encode('utf-8')).hexdigest()[:8])
    return safe[:120]


def draft_path(posting_id):
    return paths.drafts_dir() / (_safe_name(posting_id) + '.json')


def save_draft(draft, posting_id=None):
    """Write <data>/drafts/<posting_id>.json atomically and return the path."""
    pid = posting_id or draft.posting_id
    if not pid:
        raise TailorError('A draft needs a posting id to be saved.')
    path = draft_path(pid)
    if path.exists():
        # Preserve legacy choices before a draft rewrite drops unrecognised fields.
        from .resume_design import design
        design()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.draft-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
            f.write(json.dumps(draft.to_dict(), indent=2, ensure_ascii=False) + '\n')
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return path


def load_draft(posting_id):
    """The saved Draft for a posting, or None when there is none. Raises TailorError if the file is damaged."""
    path = draft_path(posting_id)
    if not path.exists():
        return None
    try:
        return Draft.from_dict(json.loads(path.read_text('utf-8')))
    except (OSError, ValueError):
        raise TailorError('The saved draft could not be read.')
