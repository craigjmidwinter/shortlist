"""Match: rank postings against a profile and say why.

rank(profile, postings, prefs=None) -> list[Ranked]. Every result lists the posting's requirements that matched
profile items (with the item ids), the requirements with no match, and human-readable reasons. Requirements come
from simple, deterministic text heuristics; a requirement matches only on evidence in the profile text (a skill
name, or a shared skill/keyword term, or enough shared content words with ONE item). Nothing is guessed.
"""
import re
from dataclasses import dataclass, field
from datetime import date

from . import ranking, rescore, rolefamily, scoring, skips, stackfit, workmode

COVERAGE_POINTS = 6.0   # a posting whose requirements are all matched gains this many points
STACK_PENALTY = 2.0

# Small generic software vocabulary. Profile skills and preferences.languages are added at run time.
GENERIC_VOCAB = (
    'python', 'java', 'javascript', 'typescript', 'go', 'rust', 'ruby', 'php', 'kotlin', 'scala', 'c++', 'c#',
    'sql', 'postgresql', 'mysql', 'redis', 'kafka', 'docker', 'kubernetes', 'terraform', 'aws', 'gcp', 'azure',
    'linux', 'git', 'react', 'node.js', 'rest', 'graphql', 'microservices', 'ci/cd', 'automated testing',
    'unit testing', 'monitoring', 'on-call', 'mentoring', 'code review', 'swift', 'android', 'ios', 'css', 'html',
)
HEADING_RX = re.compile(r'^\s*(?:#+\s*)?([A-Za-z][A-Za-z\' ’/&-]{2,60}?)\s*:?\s*$')
REQ_HEAD_RX = re.compile(r'requirement|qualification|what you.?ll need|what we.?re looking for|looking for|you have|'
                         r'you bring|what you.?ll bring|bring|must have|about you|skills|who you are|experience you', re.I)
NICE_HEAD_RX = re.compile(r'nice to have|good to have|bonus|preferred|desired|desirable|extra credit|plus', re.I)
# Headings whose bullets are the employer talking about itself: never counted as requirements.
SKIP_HEAD_RX = re.compile(r'responsibilit|what you.?ll do|what you will do|the role|duties|day to day|benefit|perk|'
                          r'what we offer|we offer|about (us|the)|who we are|how to apply|compensation|salary|our (culture|values)|'
                          r'why join|equal opportunity|life at', re.I)
# A bullet is a dash, star, dot, en or em dash (as a pasted job page leaves them), a middle dot or a number.
BULLET_RX = re.compile(r'^\s*(?:[-*\u2022\u2023\u25cf\u25aa\u25e6\u2043\u2013\u2014\u00b7\u25cb\u25a0\u2713\u27a2\u25ba]|\d+[.)])\s+(.*\S)\s*$')
REQ_CUE_RX = re.compile(r'experience (?:with|in|of|using|building|working)|proficien|knowledge of|familiar|you (?:will )?have|'
                        r'you bring|\bmust\b|required|at least|expertise|skilled|fluen|\bdegree\b|\bwrite\b|you.?ll need|'
                        r'comfortable with|strong .{0,30}(?:skills|background)', re.I)
NICE_CUE_RX = re.compile(r'is a plus|are a plus|a plus\b|nice to have|bonus|preferred|desirable|an advantage|is a bonus', re.I)
NOT_REQ_CUE_RX = re.compile(r'we offer|benefit|salary|holiday|pension|equal opportunity|apply|send us|insurance|vacation|'
                            r'paid time off|perks', re.I)
NUMBER_WORDS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10}
STOP = frozenset('''the and for with you your our are will who that this have has from into able about work working
experience experienced years year strong good great team teams role skills skill knowledge ability including such
using use used understanding familiarity proven track record plus well also more than least minimum required
requirements preferred other related excellent communication comfortable environment company across within
build building built build professional relevant industry'''.split())
# Personal-quality lines ('strong communication', 'team player'): shown apart, never counted as missing or scored.
SOFT_RX = re.compile(r'\b(?:communicat\w*|team[- ]?players?|teamwork|team spirit|collaborat\w*|interpersonal|self[- ]?starter|'
                     r'self[- ]?motivated|motivated|positive attitude|work ethic|attention to detail|detail[- ]oriented|'
                     r'problem[- ]solving|time management|organi[sz]ational skills|adaptab\w*|proactive|leadership|'
                     r'work independently|fast[- ]paced|willingness to learn|curious|passion(?:ate)?)\b', re.I)

YEARS_ONLY_RX = re.compile(r'\b(\d{1,2}|%s)\s*\+?\s*years?' % '|'.join(NUMBER_WORDS), re.I)


@dataclass
class Ranked:
    posting_id: str
    score: float
    rank: int
    reasons: list = field(default_factory=list)
    matched: list = field(default_factory=list)   # [{'requirement', 'ids', 'via'}]
    missing: list = field(default_factory=list)   # [requirement text]
    nice_to_have: list = field(default_factory=list)  # [{'requirement', 'ids'}] or text; never counted in score
    posting: dict = field(default_factory=dict)
    soft: list = field(default_factory=list)      # [requirement text] personal-quality lines; not matched, not missing, not scored

    below_floor: bool = False

    def as_dict(self):
        return {'posting_id': self.posting_id, 'score': self.score, 'rank': self.rank, 'reasons': list(self.reasons),
                'matched': [dict(m) for m in self.matched], 'missing': list(self.missing),
                'nice_to_have': list(self.nice_to_have), 'soft': list(self.soft), 'below_floor': self.below_floor}


# ---- postings -----------------------------------------------------------

def posting_dict(p):
    """Normalise a dict or a sources.base.Posting-like object to the dict the ported modules read."""
    g = (lambda k, d='': p.get(k, d)) if isinstance(p, dict) else (lambda k, d='': getattr(p, k, d))
    pid = ranking.text(g('posting_id') or g('id'))
    src = ranking.text(g('source'))
    if src and pid and not pid.startswith(src + ':') and not isinstance(p, dict):
        pid = f'{src}:{pid}'
    out = {'posting_id': pid, 'company': ranking.text(g('company')), 'title': ranking.text(g('title')),
           'location': ranking.text(g('location')), 'description': ranking.text(g('description')),
           'date_posted': ranking.text(g('date_posted') or g('posted_at')), 'url': ranking.text(g('url'))}
    for k in ('max_amount', 'is_remote'):
        if isinstance(p, dict) and k in p:
            out[k] = p[k]
    if not scoring.amount(out.get('max_amount')):
        band = scoring.comp_from_text(out['description'])
        if band:
            out['max_amount'] = band[1]
    return out


# ---- requirement extraction --------------------------------------------

def _norm(s):
    return re.sub(r'\s+', ' ', s.replace('\u2019', "'")).strip()


def extract_requirements(description):
    """(required, nice) lists of requirement lines. Bullets under a requirements heading are required; bullets
    under a nice-to-have heading are optional; bullets under responsibilities or benefits headings are neither.
    With no recognised heading every other bullet counts as required. With no bullets at all, sentences that
    state a requirement ('you will have ...', 'experience with ...') are used, and 'is a plus' ones are optional."""
    required, nice, bare = [], [], []
    mode = None
    text_ = ranking.text(description)
    for line in text_.splitlines():
        b = BULLET_RX.match(line)
        if b:
            item = _norm(b.group(1))
            if mode != 'skip':
                bare.append(item)
            if mode == 'req':
                required.append(item)
            elif mode == 'nice':
                nice.append(item)
            continue
        h = HEADING_RX.match(line)
        if h and not line.rstrip().endswith('.') and len(h.group(1).split()) <= 7:
            head = h.group(1)
            if NICE_HEAD_RX.search(head):
                mode = 'nice'
            elif REQ_HEAD_RX.search(head):
                mode = 'req'
            elif SKIP_HEAD_RX.search(head):
                mode = 'skip'
            else:
                mode = None
    if not required and not nice:
        required = bare
    if not required and not nice and not bare:
        required, nice = _prose_requirements(text_)
    return required, nice


def _prose_requirements(text_):
    required, nice = [], []
    for sent in re.split(r'(?<=[.!?])\s+|\n+', text_):
        sent = _norm(sent)
        if len(sent) < 12 or NOT_REQ_CUE_RX.search(sent) and not REQ_CUE_RX.search(sent):
            continue
        if NICE_CUE_RX.search(sent):
            nice.extend(_clauses(sent))
        elif REQ_CUE_RX.search(sent) and not NOT_REQ_CUE_RX.search(sent):
            required.extend(_clauses(sent))
    return required[:8], nice[:8]


def _clauses(sent):
    """A sentence that lists several named tools is split at commas and 'and', so 'Java and Spring, SQL' is three
    requirements and one matched tool does not count as all of them."""
    if len(re.findall(r',', sent)) < 1 and not re.search(r'\band\b', sent):
        return [sent]
    vocab_hits = [t for t in GENERIC_VOCAB if _term_rx(t).search(sent)]
    if len(vocab_hits) < 2:
        return [sent]
    parts = [x.strip(' .') for x in re.split(r',\s*(?:and\s+)?|\s+and\s+', sent) if x.strip(' .')]
    return [x for x in parts if len(x.split()) >= 1][:8] or [sent]


_AMBIGUOUS = ('go', 'rest', 'r', 'c', 'swift', 'rust', 'ruby')


def _term_rx(term):
    """A whole-word pattern for a term. Words that are also plain English ('as you go', 'the rest of') or one
    letter must be written as a name: Go, GO, R, Rest only as REST."""
    t = term.lower()
    if t == 'kubernetes':
        return re.compile(r'\b(?:kubernetes|k8s)\b', re.I)
    if t in _AMBIGUOUS or len(t) <= 2:
        names = {t.capitalize(), t.upper()} - ({t.capitalize()} if t == 'rest' else set())
        return re.compile(r'(?<![A-Za-z0-9+#])(?:%s)(?![A-Za-z0-9+#])' % '|'.join(re.escape(n) for n in sorted(names)))
    return re.compile(r'(?<![A-Za-z0-9+#])' + re.escape(t) + r'(?![A-Za-z0-9+#])', re.I)


# Words every role title shares: they say nothing about what the years were spent on.
TOPIC_STOP = STOP | frozenset('engineer engineers engineering developer developers development manager management'.split())


def _stems(s, stop=STOP):
    out = set()
    for w in re.findall(r'[a-z][a-z+#.]{2,}', s.lower()):
        w = w.strip('.')
        if len(w) >= 4 and w not in stop:
            out.add(w[:5])
    return out


# ---- profile index ------------------------------------------------------

def _items(profile):
    """[(id, kind, text, parent_id)] for roles, bullets, skills, stories (the evidence a requirement can cite)."""
    items = []
    for r in profile.get('roles') or []:
        items.append((r.get('id'), 'role', f"{r.get('title', '')} {r.get('company', '')}", None))
        for b in r.get('bullets') or []:
            items.append((b.get('id'), 'bullet', b.get('text', ''), r.get('id')))
    for project in profile.get('projects') or []:
        for b in project.get('bullets') or []:
            items.append((b.get('id'), 'project-bullet', b.get('text', ''), project.get('id')))
    for answer in profile.get('answers') or []:
        if answer.get('source') in ('you', 'coach'):   # the person's own words (core/profile.OWN_SOURCES)
            items.append((answer.get('id'), 'answer', answer.get('text', ''), None))
    for s in profile.get('skills') or []:
        items.append((s.get('id'), 'skill', s.get('name', ''), None))
    for s in profile.get('stories') or []:
        tags = ' '.join(s.get('tags') or [])
        items.append((s.get('id'), 'story', f"{s.get('title', '')} {s.get('text', '')} {tags}", None))
    return [i for i in items if i[0]]


def _vocab(profile, prefs):
    terms = {t.lower() for t in GENERIC_VOCAB}
    for s in profile.get('skills') or []:
        if s.get('name'):
            terms.add(s['name'].lower())
    for l in prefs.get('languages') or []:
        if isinstance(l, str) and l.strip():
            terms.add(l.strip().lower())
    return sorted(terms, key=lambda t: (-len(t), t))


def _ym(v):
    """(year, month) from '2019', '2019-03', 'Mar 2019' or 'March 2019'; None when unreadable."""
    t = str(v or '').strip().lower()
    m = re.match(r'(\d{4})(?:-(\d{1,2}))?$', t) or None
    if m:
        return int(m.group(1)), int(m.group(2) or 1)
    m = re.match(r'([a-z]{3})[a-z]*\.?\s+(\d{4})$', t)
    mon = 'jan feb mar apr may jun jul aug sep oct nov dec'.split()
    if m and m.group(1) in mon:
        return int(m.group(2)), mon.index(m.group(1)) + 1
    return None


def _role_span(role, today):
    s_ = _ym(role.get('start'))
    if not s_:
        return None
    e_ = _ym(role.get('end')) or (today.year, today.month)
    return s_, e_


def _role_years(role, today):
    sp = _role_span(role, today)
    return max(0.0, ((sp[1][0] - sp[0][0]) * 12 + sp[1][1] - sp[0][1]) / 12) if sp else 0.0


def _profile_years(profile, today):
    """Years from the earliest role start to the latest role end (or today), not counting years since the last job."""
    spans = [sp for sp in (_role_span(r, today) for r in profile.get('roles') or []) if sp]
    if not spans:
        return None
    lo, hi = min(sp[0] for sp in spans), max(sp[1] for sp in spans)
    return round(((hi[0] - lo[0]) * 12 + hi[1] - lo[1]) / 12)


def _role_text(r):
    return ' '.join([r.get('title', ''), r.get('company', '')] + [b.get('text', '') for b in r.get('bullets') or []])


def _role_is_about(role, topic):
    """A role is about a topic when its title names it, or one bullet names two of its words, or two bullets name it.
    One passing mention ('the sales data') does not turn a retail role into years of data analysis."""
    if topic & _stems(role.get('title', ''), TOPIC_STOP):
        return True
    shares = [len(topic & _stems(b.get('text', ''), TOPIC_STOP)) for b in role.get('bullets') or []]
    return any(n >= 2 for n in shares) or sum(1 for n in shares if n >= 1) >= 2


def _num(tok):
    return int(tok) if tok.isdigit() else NUMBER_WORDS[tok.lower()]


def requirement_topic(requirement):
    """Ignore boilerplate and word order, retain numbers and distinct tool names."""
    words = re.findall(r'[a-z0-9+#]+', requirement.lower().replace('k8s', 'kubernetes'))
    filler = set('a the with of in using experience knowledge proficiency proficient strong hands on required '
                 'must have you and working familiarity skilled expertise practical solid proven'.split())
    return ' '.join(sorted(set(words) - filler)) or requirement.lower().strip()


def link_key(requirement):
    """How an answer names a requirement it was linked to ("Use that answer", core/fitq.py): case and spacing aside."""
    return ' '.join((requirement or '').lower().split())


def linked_answers(profile, req):
    """Ids of the person's answers linked to this requirement: one answer, counted as evidence for it too."""
    key = link_key(req)
    return sorted(a['id'] for a in profile.get('answers') or []
                  if a.get('source') in ('you', 'coach') and a.get('id') and key in (a.get('links') or []))


def match_requirement(req, items, vocab, profile, today):
    """Return (ids, via) for a requirement, or ([], '') when the profile has no evidence.

    'N years of X' counts only the years of roles whose own text mentions X; a skill with no role behind it is
    matched on the skill alone and says so. An answer the person linked to the requirement counts as its evidence."""
    linked = linked_answers(profile, req)
    if linked:
        return linked, 'your answer, linked'
    terms = [t for t in vocab if _term_rx(t).search(req)]
    y = YEARS_ONLY_RX.search(req)
    need = _num(y.group(1)) if y else 0
    roles = profile.get('roles') or []
    ids, via = [], []
    if terms:
        for iid, kind, txt, parent in items:
            if any(_term_rx(t).search(txt) for t in terms):
                ids.append(iid)
                if parent and parent not in ids:
                    ids.append(parent)
        if not ids:
            return [], ''
        label = 'term: ' + ', '.join(terms)
        if need:
            evid = [r for r in roles if any(_term_rx(t).search(_role_text(r)) for t in terms)]
            if evid:
                have = sum(_role_years(r, today) for r in evid)
                if have + 0.1 < need:
                    return [], ''
                label += f' ({have:.0f} years in roles that mention it)'
            else:
                label += ' (listed as a skill; years not shown in your roles)'
        return sorted(set(ids)), label
    if y:
        topic = _stems(YEARS_ONLY_RX.sub('', req), TOPIC_STOP)
        if topic:  # years of something specific: only roles that talk about it count
            evid = [r for r in roles if _role_is_about(r, topic)]
            have = sum(_role_years(r, today) for r in evid)
            if evid and have + 0.1 >= need:
                return sorted(r['id'] for r in evid if r.get('id')), f'{have:.0f} years in matching roles'
            return [], ''
        have = _profile_years(profile, today)
        if have is not None and have >= need:
            return sorted(r['id'] for r in roles if r.get('id')), f'{have} years of roles'
        return [], ''
    # A single unfamiliar tool cannot clear the two-word threshold. Require a literal
    # whole-word mention in the user's evidence, never the question or its metadata.
    key = requirement_topic(req)
    if ' ' not in key and len(key) >= 4 and key not in STOP:
        direct = [iid for iid, kind, txt, parent in items
                  if kind in ('answer', 'project-bullet', 'bullet') and _term_rx(key).search(txt)]
        if direct:
            return sorted(set(direct)), 'term: ' + key
    want = _stems(req)
    best = None
    for iid, kind, txt, parent in items:
        if kind == 'skill':
            continue
        shared = want & _stems(txt)
        if len(shared) >= 2 and (best is None or len(shared) > len(best[1])):
            best = (iid, shared, parent)
    if best:
        ids = [best[0]] + ([best[2]] if best[2] else [])
        return sorted(set(ids)), 'words: ' + ', '.join(sorted(best[1]))
    return [], ''


# ---- ranking ------------------------------------------------------------

def _wants_ml_axis(prefs):
    if any(isinstance(a, dict) and a.get('id') == 'ml-fit' for a in prefs.get('scoring_axes') or []):
        return True
    return bool(re.search(r'\b(ml|ai|machine learning|mlops|llm)\b', str(prefs.get('role_family') or ''), re.I))


def _is_soft(req, vocab):
    """A personal-quality line with no tool, skill or years in it."""
    return bool(SOFT_RX.search(req)) and not YEARS_ONLY_RX.search(req) and not any(_term_rx(t).search(req) for t in vocab)


def _score_one(p, profile, prefs, items, vocab, today):
    required, nice = extract_requirements(p['description'])
    matched, missing = [], []
    soft_all = [r for r in required if _is_soft(r, vocab)]
    required = [r for r in required if r not in soft_all]
    for req in required:
        ids, via = match_requirement(req, items, vocab, profile, today)
        (matched.append({'requirement': req, 'ids': ids, 'via': via}) if ids else missing.append(req))
    nice_out = []
    for req in nice:
        ids, via = match_requirement(req, items, vocab, profile, today)
        nice_out.append({'requirement': req, 'ids': ids, 'via': via})

    rec = dict(p)
    rec['hands_on_score'], rec['hands_on_signals'] = scoring.hands_on_score(p['title'], p['description'])
    rec['ml_fit_score'], _ = scoring.ml_fit_score(p['title'], p['description'])
    if not _wants_ml_axis(prefs):  # the ML-infra axis is opt-in: it must not colour a data analyst's or a Java developer's list
        rec['ml_fit_score'] = 0
    rec['is_ai_role'] = scoring.is_ai_role(p['title'], p['description'])
    rec['branch'] = scoring.infer_branch(p['title'], p['description'], 'ic')
    rec['is_remote'] = workmode.classify(rec, prefs)['mode'] == 'remote'
    rec['below_comp_floor'] = scoring.below_comp_floor(rec, prefs)
    bd = ranking.score_breakdown(rec, prefs)
    reasons = list(bd['reasons']) + list(bd['red_flags']) + scoring.fit_reasons(rec, prefs)

    total = bd['total']
    if required:
        partial = sum('years not shown' in m['via'] for m in matched)
        cov = (len(matched) - partial * 0.5) / len(required)
        if partial:
            reasons.append(f'{partial} with unverified years count half')
        if not matched:
            total -= STACK_PENALTY
            reasons.append(f'no evidence for any stated requirement ({-STACK_PENALTY:+g})')
        total += COVERAGE_POINTS * cov
        reasons.insert(0, f'matches {len(matched)} of {len(required)} stated requirements ({COVERAGE_POINTS * cov:+g})')
    elif soft_all:
        reasons.insert(0, 'only personal-quality requirements found (listed, not scored)')
    else:
        reasons.insert(0, 'no requirement list found in the posting text')
    mismatch = stackfit.primary_mismatch(rec, prefs)
    if mismatch:
        total -= STACK_PENALTY
        reasons.append(f'posting leans on {mismatch}, outside your listed languages ({-STACK_PENALTY:+g})')
    if rec['below_comp_floor']:
        total -= STACK_PENALTY
        reasons.append(f'below your pay floor ({-STACK_PENALTY:+g})')
    weighted = rescore.apply_branch_weight(total, rec['branch'], prefs)
    if weighted != total:
        reasons.append(f"{rec['branch']} branch weight ({weighted - total:+g})")
    total = weighted
    seen, uniq = set(), []
    for r in reasons:
        if r not in seen:
            seen.add(r)
            uniq.append(r)
    return round(total, 2), uniq, matched, missing, nice_out, rec, soft_all


_FUNCTIONS = {
    'sales': r'sales|account (?:executive|manager|management)|business development|selling|prospecting|revenue operations|partnerships',
    'marketing': r'marketing|marketer|brand|advertising|seo|campaigns?|public relations|demand generation|copywriter',
    'recruiting': r'recruit(?:er|ing|ment)|talent|sourcing|headhunter|staffing',
    'finance': r'finance|financial|account(?:ing|ant|s payable|s receivable)|payroll|audit(?:or|ing)?|controller|treasury|cfo|bookkeep(?:er|ing)',
    'customer support': r'customer (?:success|support|service|experience)|client (?:success|services)|technical support|help ?desk|service desk|support',
    'hr': r'hr|hrbp|people|human resources|employee relations|benefits|compensation|workforce|personnel',
    'legal': r'legal|counsel|lawyer|attorney|paralegal|litigation|law|contracts?',
}
_ENGINEERING = re.compile(r'\b(?:engineer(?:ing)?|software|development|developer|technical|technology|cto|'
                          r'architect(?:ure)?|platform|infrastructure|programmer|sre|devops|backend|frontend)\b', re.I)


def _function(text, skill=False):
    if re.search(r'\b(?:software|platform|data|backend|frontend|security) engineer(?:ing)?\b', text, re.I):
        return 'engineering'
    for family, pattern in _FUNCTIONS.items():
        if re.search(r'\b(?:' + pattern + r')\b', text, re.I):
            return family
    if _ENGINEERING.search(text) and not scoring.NOT_SOFTWARE.search(text):
        return 'engineering'
    if skill and (rolefamily.SOFT_DUTIES.search(text) or re.search(
            r'\b(?:sql|terraform|linux|coding|programming|system design|continuous delivery|agile|scrum)\b', text, re.I)):
        return 'engineering'


def _infer_function(profile):
    hints = [_function(h.get('text') or '') for h in profile.get('headlines') or []]
    hints.append(_function(profile.get('summary') or ''))
    votes = [_function(r.get('title') or '') for r in profile.get('roles') or []]
    # One old job without corroboration is not a majority for a career changer.
    if votes and not votes[0] and sum(map(bool, votes)) == 1:
        only = next(filter(None, votes))
        if only not in hints and not any(_function(s.get('name') or '', skill=True) == only
                                         for s in profile.get('skills') or []):
            return None
    if not any(votes):
        votes = [_function(s.get('name') or '', skill=True) for s in profile.get('skills') or []]
    votes = [v for v in votes if v]
    if not votes:
        return next(filter(None, hints), None)
    return max(dict.fromkeys(votes), key=lambda v: (votes.count(v), hints.count(v)))


_ENGINEERING_TOKEN = re.compile(
    r'\b(?:engineer(?:ing)?|developer|development|software|technical|platform|sre|site\s+reliability|'
    r'data|infrastructure|architect)\b', re.I)
_COLLISIONS = re.compile(r'\b(?:' + '|'.join(_FUNCTIONS.values()) + r'|success|operations)\b', re.I)


def _outside_function(job, prefs, inferred):
    title = job['title']
    explicit = (prefs.get('role_family') or '').strip().lower()
    if explicit:
        target = _function(explicit)
        if target in _FUNCTIONS:
            return _function(title) != target
        words = rolefamily.disciplines(prefs)
        if not rolefamily.is_software(prefs) and not set(words) <= {'engineering', 'engineer', 'platform'}:
            return rolefamily.family(job, prefs)[0] != 'target'
    elif not inferred:
        return False
    elif inferred != 'engineering':
        return _function(title) != inferred
    # Ignore function keywords in engineering titles, including in the secondary
    # exclusion lists. Independent exclusions (e.g. civil engineer) still apply.
    engineering = _ENGINEERING_TOKEN.search(title)
    if engineering:
        title = _COLLISIONS.sub(' ', title)
    if _function(title) in _FUNCTIONS or scoring.NOT_SOFTWARE.search(title):
        return True
    if any(re.search(rx, title, re.I) for group, rx in rolefamily.OTHER_TITLES if group != 'mobile'):
        return True
    return not (engineering or rolefamily.SOFTWARE_TITLE.search(title) or rolefamily.LEAD_TITLE.search(title)
                or _ENGINEERING.search(title))


def rank(profile, postings, prefs=None, include_hidden=False):
    """Rank postings for a profile. Deterministic: score desc, then branch rank, company, title, posting id.

    `prefs` defaults to the profile's own preferences. Postings the profile's skip_lists hide are dropped unless
    include_hidden. Postings the user skipped in the app are handled by core/picks.py, not here.
    """
    prefs = ranking.preferences(profile if prefs is None else prefs)
    items, vocab, today = _items(profile), _vocab(profile, prefs), date.today()
    inferred = _infer_function(profile) if not (prefs.get('role_family') or '').strip() else None
    rows = []
    for raw in postings:
        p = posting_dict(raw)
        if not p['posting_id']:
            continue
        skipped = skips.profile_skipped(p, prefs)
        if skipped and not include_hidden:
            continue
        total, reasons, matched, missing, nice, rec, soft = _score_one(p, profile, prefs, items, vocab, today)
        if skipped:
            reasons.append('excluded by profile skip list')
        low_level = ranking.seniority_band(p, prefs) == ranking.BAND_HIDDEN
        if low_level:
            reasons.append('below your seniority floor')
        outside = _outside_function(p, prefs, inferred)
        if outside:
            reasons.append('outside your role family')
            total = min(total, 0)
        below_floor = outside or low_level or rec['below_comp_floor']
        key = (-total, ranking.branch_rank(rec['branch'], prefs), p['company'].lower(), p['title'].lower(), p['posting_id'])
        rows.append((key, Ranked(p['posting_id'], total, 0, reasons, matched, missing, nice, p, soft, below_floor)))
    rows.sort(key=lambda r: r[0])
    out = []
    for i, (_k, r) in enumerate(rows, 1):
        r.rank = i
        out.append(r)
    return out
