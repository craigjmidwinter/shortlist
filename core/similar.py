"""Similar questions: a question the person already answered or declined does not come back as new.

Plain code, no model and no embeddings: the word overlap below.
- Tokens: the distinctive words of a question: its text plus the requirement it came from, with the posting's trailing
  citation stripped. Lowercase. Crude suffix stripping (ies->y, sses->ss, ing, ed, a trailing s, each with a length
  limit). At least 4 characters. A stop list is dropped, and so is a "shell" list of words every question shares
  (experience, team, role, built, system, requirement, and the words of the app's own question templates). Only a
  question's first-round text counts, never a follow-up: follow-ups come from a fixed vocabulary.
- Similar: at least MIN_SHARED shared tokens AND an overlap coefficient (shared / the smaller set) of at least
  SIMILAR_AT. Not Jaccard: a question that quotes a long posting line still matches a short one asking the same thing.
- Compared against (history()): every answered or declined question on any posting (the fit questions and the fit
  check), the knowledge-base gaps answered or declined (core/kb_questions.py) and the Common gaps decisions.

A match never answers or declines anything by itself: core/fitq.py shows it, and the person decides.
"""
import re

from . import match

MIN_SHARED = 3
SIMILAR_AT = 0.30
MAX_MATCHES = 2

STOP = frozenset('''
a about above after again against all also am an and any are as at be because been before being below between both
but by can could did do does doing down during each else ever every few for from further had has have having he her
here hers him his how if in into is it its itself just more most much must need needs no nor not now of off on once
only or other ought our ours out over own per same shall she should since so some such than that the their theirs
them then there these they this those through to too under until up upon very was we were what when where which
while who whom why will with within without would yet you your yours
'''.split())

# Words every question shares, so they say nothing about what it asks: the posting boilerplate words (engineer,
# business, entry, cover, clause, first and the like, among them the job-search panel's shell words that
# tests/similar_test.py lists), and the words
# of the app's own question templates (core/fitq.question_text, core/kb_questions.QUESTIONS and OTHER_QUESTION, the
# Common gaps "Have you done this?"). tests/similar_test.py checks that each template alone has no tokens.
SHELL = frozenset('''
experience experienced expertise team teams role roles built build building system systems requirement requirements
require required work worked working works year years strong solid proven skill skills knowledge ability able good
great excellent familiarity familiar understanding using used hands plus preferred bonus nice demonstrated track
record professional relevant related environment company including industry least minimum ideally candidate
posting asks profile shows nothing close something says outright some done what one sentence words number helps many
big faster skip lead got better cheaper changed because else worth bullet where came change tell does have yet when
there this that just
engineer engineers engineering developer developers business entry cover letter clause first position positions
opportunity opportunities responsibility responsibilities responsible duty duties qualification qualifications
qualified applicant applicants apply application applications job jobs hiring hire ideal seeking looking join level
senior junior mid various multiple ensure closely effectively successful successfully across organization
organisation department description equivalent degree desired essential key core
actually first second third fourth fifth sixth give given gives giving include includes involve involved involves
involving item items line lines name names people person persons platform platforms resume resumes roughly said
section sections someone thing things title titles yourself
'''.split())

# a trailing reference to where the line came from: "(line 4)", "[2]", "(posting P1, line 3)", "(source: ...)"
CITATION_RX = re.compile(r'\s*[(\[](?:[^)\]]*\d[^)\]]*|\s*(?:posting|line|source|see)\b[^)\]]*)[)\]]\s*[.;:]?\s*$', re.I)


def strip_citation(text):
    t = text or ''
    while True:
        s = CITATION_RX.sub('', t)
        if s == t:
            return s.strip()
        t = s


def stem(w):
    """Crude suffix stripping, with the length limits that keep short words whole."""
    if len(w) > 4 and w.endswith('ies'):
        return w[:-3] + 'y'
    if w.endswith('sses'):
        return w[:-2]
    if len(w) > 5 and w.endswith('ing'):
        return w[:-3]
    if len(w) > 4 and w.endswith('ed'):
        return w[:-2]
    if len(w) > 3 and w.endswith('s') and not w.endswith(('ss', 'us', 'is')):
        return w[:-1]
    return w


def tokens(text, requirement=''):
    """The distinctive words of a question (its first-round text) plus the requirement it came from."""
    out = set()
    for part in (text, requirement):
        for w in re.findall(r'[a-z][a-z0-9+#]*', strip_citation(part or '').lower()):
            if w in STOP or w in SHELL:
                continue
            s = stem(w)
            if len(s) >= 4 and s not in STOP and s not in SHELL:
                out.add(s)
    return out


def passes(shared, coefficient):
    """Both floors: at least MIN_SHARED shared tokens and an overlap coefficient of at least SIMILAR_AT."""
    return shared >= MIN_SHARED and coefficient >= SIMILAR_AT - 1e-9


def overlap(a, b):
    """(shared token count, overlap coefficient over the smaller set)."""
    if not a or not b:
        return 0, 0.0
    n = len(a & b)
    return n, n / min(len(a), len(b))


def similar(a, b):
    return passes(*overlap(a, b))


def first_sentence(text):
    t = re.sub(r'\s+', ' ', text or '').strip()
    return re.split(r'(?<=[.!?])\s+', t, maxsplit=1)[0]


# ---- what the person answered or declined before ----------------------------------------------------------------

KB_LABEL = 'Build your knowledge base'
COMMON_LABEL = 'Common gaps'
_req_cache = {}


def _requirements(p):
    """{row id: requirement} for one stored posting (cached on its id and text)."""
    from . import fit
    key = (p.get('id'), hash(p.get('description') or ''))
    if key not in _req_cache:
        if len(_req_cache) > 2000:
            _req_cache.clear()
        req, nice = match.extract_requirements(p.get('description') or '')
        _req_cache[key] = {fit.row_id(r): r for r in list(req) + list(nice)}
    return _req_cache[key]


def posting_label(p):
    return ' at '.join(x for x in ((p.get('title') or '').strip(), (p.get('company') or '').strip()) if x) or p.get('id') or ''


def history(profile, state, postings):
    """Every answered or declined question, as [{kind: answered|declined, label, tokens, requirement, ...}].
    postings: the stored postings as dicts (id, title, company, description), for labels and requirement text."""
    from . import fit, kb_questions
    by_id = {p.get('id'): p for p in postings}
    reqs = {pid: _requirements(p) for pid, p in by_id.items()}
    where = {}   # row id -> the first posting whose requirement it is
    for pid in sorted(reqs):
        for rid in reqs[pid]:
            where.setdefault(rid, pid)
    common = state.get('_common') or {}
    common_req = state.get('_common_req') or {}
    common_yes = {common_req.get(k, k) for k, v in common.items() if v == 'yes'}
    out = []
    for a in profile.get('answers') or []:
        if a.get('source') not in ('you', 'coach') or not (a.get('text') or '').strip():
            continue
        req = a.get('requirement') or ''
        if a.get('gap'):
            label = KB_LABEL
        elif req and req in common_yes:
            label = COMMON_LABEL
        elif a.get('posting_label'):
            label = a['posting_label']
        elif a.get('posting_id') in by_id:
            label = posting_label(by_id[a['posting_id']])
        elif req and fit.row_id(req) in where:
            label = posting_label(by_id[where[fit.row_id(req)]])
        else:
            label = 'an earlier question'
        out.append({'kind': 'answered', 'label': label, 'tokens': tokens(a.get('question') or '', req), 'requirement': req,
                    'answer_id': a.get('id'), 'answer': first_sentence(a.get('text'))})
    for pid, e in sorted(state.items()):
        if pid.startswith('_') or not isinstance(e, dict) or pid not in by_id:
            continue
        no = list(e.get('declined') or []) + [rid for rid, v in (e.get('answers') or {}).items()
                                               if isinstance(v, dict) and v.get('answer') == 'no']
        for rid in dict.fromkeys(no):
            req = reqs[pid].get(rid)
            if req:
                out.append({'kind': 'declined', 'label': posting_label(by_id[pid]), 'tokens': tokens('', req),
                            'requirement': req, 'posting_id': pid, 'row_id': rid})
    for k, v in sorted(common.items()):
        if v == 'no':
            req = common_req.get(k, k)
            out.append({'kind': 'declined', 'label': COMMON_LABEL, 'tokens': tokens('', req), 'requirement': req})
    kb_state = state.get('_kb_state') or {}
    if any(st == 'declined' for st in kb_state.values()):
        gaps = {g['id']: g for g in kb_questions.find(profile)}
        for gid, st in sorted(kb_state.items()):
            if st == 'declined' and gid in gaps:
                g = gaps[gid]
                out.append({'kind': 'declined', 'label': KB_LABEL, 'tokens': tokens(g['question'], g['label']),
                            'requirement': g['question']})
    return out


def matches(toks, past, kind):
    """The past questions of one kind similar to these tokens, closest first, at most MAX_MATCHES."""
    scored = []
    for h in past:
        if h['kind'] != kind:
            continue
        n, c = overlap(toks, h['tokens'])
        if passes(n, c):
            scored.append((-c, -n, len(scored), h))
    scored.sort(key=lambda x: x[:3])
    return [dict(h, shared=-n, score=round(-c, 2)) for c, n, _i, h in scored[:MAX_MATCHES]]
