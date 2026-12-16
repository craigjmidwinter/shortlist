"""Fact guard: flag numbers, names and credentials in a drafted resume or cover letter that appear nowhere
in the user's own record.

The record is: the profile (profile.json), the posting (job.md) and answers.md in the job folder, verified
claims in claims.json, and fit-answers.json, all under the data folder (core/paths.py). It is a presence test,
not proof: an invented claim phrased in words the record also uses passes. claims.json may also carry a
`deny` list of retired phrases that must never reappear.
"""
import json
import re
import sys
from pathlib import Path

from . import paths
from . import profile as _profile
from . import safe_regex

BACKING_STATUS = {'verified', 'confirmed'}


def load_ledger():
    p = paths.claims_path()
    if not p.exists():
        return {'deny': [], 'claims': []}
    try:
        data = json.loads(p.read_text('utf-8'))
    except (OSError, ValueError):
        return {'deny': [], 'claims': []}
    if not isinstance(data, dict):
        return {'deny': [], 'claims': []}
    return {'deny': [d for d in data.get('deny', []) if isinstance(d, dict)],
            'claims': [c for c in data.get('claims', []) if isinstance(c, dict)]}


MAX_PATTERN = 300
_compiled = {}


def pattern_problem(pattern):
    """'' when a deny pattern runs as a regular expression, else the plain-English reason it does not. Patterns
    run in core/safe_regex.py: a linear-time engine (a Thompson NFA run as a lazily built DFA) that cannot backtrack,
    so (a+)+$, 80-way alternations, {m,n} repeats and optional groups are all safe. Refused: patterns longer than
    MAX_PATTERN, ones Python cannot compile, and back-references, look-arounds and the like, which no DFA can run.
    A refused pattern is kept and matched as literal text (case ignored); the import lists it with this reason."""
    if not isinstance(pattern, str) or not pattern.strip():
        return 'it is empty'
    if len(pattern) > MAX_PATTERN:
        return 'it is longer than %d characters' % MAX_PATTERN
    try:
        re.compile(pattern)
    except (re.error, RecursionError, OverflowError):
        return 'it is not a valid regular expression'
    return safe_regex.problem(pattern)


def safe_pattern(pattern):
    """True when the pattern runs as a regular expression (pattern_problem is '')."""
    return not pattern_problem(pattern)


usable_pattern = safe_pattern


class _Literal:
    """A refused pattern, matched as literal text with case ignored: linear, never a regular expression."""

    def __init__(self, text):
        self.text = text.lower()

    def search(self, line):
        i = (line or '').lower().find(self.text)
        return ('hit', i + len(self.text)) if i >= 0 else ('miss', -1)


def _rx(pattern):
    """The matcher of a deny pattern, built once: a safe_regex.Pattern, or a _Literal for a refused pattern.
    None when the pattern is empty or not text."""
    if not isinstance(pattern, str) or not pattern.strip():
        return None
    if pattern not in _compiled:
        _compiled[pattern] = safe_regex.Pattern(pattern) if safe_pattern(pattern) else _Literal(pattern)
    return _compiled[pattern]


def _search(pattern, text):
    """(hit, end) for one pattern on one text. Fails closed: a text over safe_regex.MAX_TEXT characters, or a match
    that runs past its time budget, counts as a hit (the line is denied) and is logged without the text."""
    rx = _rx(pattern)
    if rx is None:
        return False, -1
    status, end = rx.search(text or '')
    if status in ('long', 'budget'):
        print('deny pattern check %s; the line is counted as denied' % (
            'skipped a line over %d characters' % safe_regex.MAX_TEXT if status == 'long' else 'ran out of time'),
            file=sys.stderr)
        return True, max(end, 0)
    return status == 'hit', end


def ledger_deny():
    """The deny patterns of claims.json: [{'pattern', 'near', 'id'}]. Every non-empty pattern counts: one the
    engine refuses is matched as literal text (see pattern_problem)."""
    out = []
    for d in load_ledger()['deny']:
        if _rx(d.get('pattern')) is not None:
            out.append({'pattern': d['pattern'], 'near': d.get('near') or '', 'id': str(d.get('id') or '')})
    return out


def deny_list(profile):
    """Everything that must never reach a resume: the profile's `deny` phrases, then the deny patterns of
    claims.json (the fact ledger, read at call time). Pass the result to deny_match()."""
    return [x for x in (profile or {}).get('deny') or [] if isinstance(x, str)] + ledger_deny()


def deny_match(text, phrases):
    """The first entry of a deny list that the text matches, else ''. A phrase (things the person says are not true
    of them) is matched as words, case and spacing ignored, never as part of a longer word. A pattern from the fact
    ledger ({'pattern', 'near'}, see deny_list) is a regular expression run in linear time (core/safe_regex.py; a
    refused pattern is literal text), matched only when `near` also matches. A text too long to check, or a check
    past its time budget, counts as a match (fails closed)."""
    flat = ' '.join(re.findall(r"[a-z0-9+#.'\u2019-]+", (text or '').lower()))
    for ph in phrases or []:
        if isinstance(ph, dict):
            if _search(ph.get('pattern'), text)[0] and (not ph.get('near') or _search(ph.get('near'), text)[0]):
                return ph['pattern']
            continue
        want = ' '.join(re.findall(r"[a-z0-9+#.'\u2019-]+", ph.lower())) if isinstance(ph, str) else ''
        if want and re.search(r'(?<![a-z0-9])' + re.escape(want) + r'(?![a-z0-9])', flat):
            return ph.strip()
    return ''


def denied_in(lines, ledger):
    out = []
    for d in ledger.get('deny', []):
        if _rx(d.get('pattern')) is None:
            continue
        for line in lines:
            hit, end = _search(d.get('pattern'), line)
            if hit and (not d.get('near') or _search(d.get('near'), line)[0]):
                out.append(('denied', d.get('id', '?'), f'...{line[max(0, end - 60):end + 30]}... | {d.get('reason', '')}'[:260]))
                break
    return out
NUMBER = re.compile('(?<![\\w.])(\\d{1,3}(?:[, \xa0\u202f]\\d{3})+|\\d+(?:\\.\\d+)?)\\s*(k|m|%)?(?![\\w])', re.I)
TOKEN = re.compile("[A-Za-z][A-Za-z0-9.+#&'’/-]*[A-Za-z0-9+#]|[A-Za-z]")
CAPITALISED = re.compile('^(?:[A-Z][A-Za-z0-9]*|[A-Z]{2,}[A-Za-z0-9]*)(?:[.+#&/-][A-Za-z0-9]+)*$')
CREDENTIAL = re.compile("\\b(certified|certification|certificate|licensed|licence|license|accredited|chartered|mba|ph\\.?d|doctorate|master'?s|bachelor'?s|pmp|cissp|cpa|pe)\\b", re.I)
NOT_NAMES = {'i', "i'm", "i've", "i'd", "i'll", 'ok', 'january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november', 'december', 'jan', 'feb', 'mar', 'apr', 'jun', 'jul', 'aug', 'sep', 'sept', 'oct', 'nov', 'dec', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday', 'present', 'canada', 'canadian', 'north', 'south', 'east', 'west', 'american', 'america', 'european', 'europe', 'asia', 'asian', 'united', 'states'}

def _number_value(digits, suffix):
    if re.fullmatch('\\d{1,3}(?:[, \xa0\u202f]\\d{3})+', digits):
        v = float(re.sub('\\D', '', digits))
    else:
        v = float(digits)
    s = (suffix or '').lower()
    return v * 1000 if s == 'k' else v * 1000000 if s == 'm' else v

def numbers_in(text):
    return [(m.group(0).strip(), _number_value(m.group(1), m.group(2))) for m in NUMBER.finditer(text)]

def words_in(text):
    return {w.lower().rstrip(".'’") for w in TOKEN.findall(text)}

class Sources:

    def __init__(self, parts):
        text = '\n'.join((p for p in parts if p))
        self.text = text.lower()
        self.words = words_in(text)
        self.numbers = {v for _raw, v in numbers_in(text)}

    def has_word(self, w):
        w = w.lower().rstrip(".'’")
        if w.endswith(("'s", '’s')):
            w = w[:-2]
        return w in self.words or w.replace('-', ' ') in self.text or w.replace('-', '') in self.words

    def has_number(self, v):
        return v in self.numbers

def _flatten(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _flatten(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from _flatten(v)

def load_sources(job_dir, profile=None):
    """Everything the user has said is true. `profile` is a profile dict; None reads the saved profile."""
    job_dir = Path(job_dir)
    parts = []
    if profile is None:
        try:
            profile = _profile.load()
        except _profile.ProfileError:
            profile = None
    if profile is not None:
        parts.extend(_flatten({k: v for k, v in profile.items() if k != 'preferences'}))
    for name in ('job.md', 'answers.md'):
        p = job_dir / name
        if p.exists():
            parts.append(p.read_text('utf-8', errors='replace'))
    parts.extend((c.get('fact', '') for c in load_ledger()['claims'] if c.get('status') in BACKING_STATUS))
    fa = paths.fit_answers_path()
    if fa.exists():
        try:
            parts.extend(_flatten(json.loads(fa.read_text('utf-8'))))
        except ValueError:
            pass
    return Sources(parts)


def employer_text(path):
    text = re.sub('^---\\n.*?\\n---\\n', '', Path(path).read_text('utf-8', errors='replace'), flags=re.S)
    text = re.split('\\n##\\s+(?:Gaps|Notes)\\b', text)[0]
    text = re.sub('<!--.*?-->', '', text, flags=re.S)
    out = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith('#') or s.startswith('contact:') or ('@' in s):
            continue
        s = re.sub('\\((?:answer|bank|id):[^)]*\\)|\\b(?:answer|bank|id):[\\w-]+', '', s)
        s = re.sub('^tagline:\\s*', '', s)
        s = re.sub('[*`]+', '', s)
        out.append(s)
    return out

def _sentences(line):
    return [p for p in re.split('(?<=[.!?:;])\\s+|\\s+[|•]\\s+|\\s+-\\s+', line) if p.strip()]

def check_lines(lines, sources):
    found, seen = ([], set())

    def add(kind, tok, ctx):
        key = (kind, tok.lower())
        if key not in seen:
            seen.add(key)
            found.append((kind, tok, ctx.strip()[:90]))
    for line in lines:
        words = [w for w in line.split() if w[:1].isalpha()]
        titled = len(words) >= 4 and sum((1 for w in words if w[:1].isupper())) / len(words) >= 0.6
        for raw, v in numbers_in(line):
            if not sources.has_number(v):
                i = line.find(raw)
                add('number', raw, line[max(0, i - 40):i + 50])
        for m in CREDENTIAL.finditer(line):
            if not sources.has_word(m.group(0)):
                add('credential', m.group(0), line[max(0, m.start() - 40):m.end() + 40])
        for sent in _sentences(line):
            sent = re.sub('^[-*\\u2022]\\s+', '', sent.strip())
            toks = sent.split()
            for idx, raw in enumerate(toks):
                if idx == 0 and (not titled):
                    continue
                tok = raw.strip('()[]{}"“”,;:!?').rstrip('.')
                pieces = [x for x in re.split('[/]|-(?=[A-Za-z])', tok) if x]
                for part in pieces:
                    part = re.sub("['\\u2019]s$", '', part)
                    if len(part) < 2 or not CAPITALISED.match(part) or part.lower() in NOT_NAMES or part.isdigit() or CREDENTIAL.fullmatch(part):
                        continue
                    if titled and (not re.search('[A-Z].*[A-Z]|\\d', part)):
                        continue
                    if sources.has_word(part) or (part.endswith('s') and part[:-1].isupper() and sources.has_word(part[:-1])):
                        continue
                    i = sent.find(part)
                    add('name', part, sent[max(0, i - 35):i + 45])
    return found

def check_document(path, sources):
    lines = employer_text(path)
    return denied_in(lines, load_ledger()) + check_lines(lines, sources)

def check_job(job_dir, profile=None):
    job_dir = Path(job_dir)
    src = load_sources(job_dir, profile)
    out = {}
    for name in ('resume.md', 'cover-letter.md'):
        p = job_dir / name
        if p.exists():
            out[name] = check_document(p, src)
    return out

def report(job_dir, profile=None, say=print):
    job_dir = Path(job_dir)
    results = check_job(job_dir, profile)
    total = sum((len(v) for v in results.values()))
    if not total:
        say('  fact guard: every number, name and credential in the documents is in your profile, the posting or a fit answer (a presence test, not proof)')
        return 0
    denied = [(n, r) for n, rows in results.items() for r in rows if r[0] == 'denied']
    if denied:
        say(f'  DENIED CLAIM: {len(denied)} retired claim(s) in the documents. Remove before anything is sent.')
        for name, (_k, tok, ctx) in denied:
            say(f'    ✗ {name}: [{tok}] {ctx}')
    rest = total - len(denied)
    if rest:
        say(f'  FACT GUARD: {rest} claim(s) in the documents found nowhere in your profile, the posting or your fit answers')
    for name, rows in results.items():
        for kind, tok, ctx in rows:
            if kind != 'denied':
                say(f'    · {name}: {kind} {tok!r}  ...{ctx}...')
    say('  Each is either a claim to cut or a fact to add to your profile first. This check cannot')
    say('  see an invented claim phrased in words the corpus also uses.')
    return total
